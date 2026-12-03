import AppKit
import Carbon
import CoreGraphics
import IOKit
import IOKit.pwr_mgt

struct DisplayFailure: LocalizedError {
    let detail: String
    var errorDescription: String? { detail }

    init(_ detail: String) {
        self.detail = detail
    }
}

typealias SetDisplayEnabled = @convention(c) (CGDisplayConfigRef?, CGDirectDisplayID, Bool) -> CGError
let setDisplayEnabled = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "CGSConfigureDisplayEnabled")
    .map { unsafeBitCast($0, to: SetDisplayEnabled.self) }

func displayIDs(online: Bool = false) -> Set<CGDirectDisplayID> {
    var ids = [CGDirectDisplayID](repeating: 0, count: 32)
    var count: UInt32 = 0
    let result = online ? CGGetOnlineDisplayList(UInt32(ids.count), &ids, &count)
                        : CGGetActiveDisplayList(UInt32(ids.count), &ids, &count)
    guard result == .success else { return [] }
    return Set(ids.prefix(Int(count)))
}

func activeDisplays() -> Set<CGDirectDisplayID> { displayIDs() }

func waitUntil(_ predicate: () -> Bool, seconds: TimeInterval = 5) -> Bool {
    let deadline = ProcessInfo.processInfo.systemUptime + seconds
    repeat {
        if predicate() { return true }
        Thread.sleep(forTimeInterval: 0.1)
    } while ProcessInfo.processInfo.systemUptime < deadline
    return false
}

func configureDisplays(
    _ change: (CGDisplayConfigRef?) -> CGError
) -> CGError {
    var config: CGDisplayConfigRef?
    let begin = CGBeginDisplayConfiguration(&config)
    guard begin == .success else { return begin }

    let result = change(config)
    guard result == .success else {
        CGCancelDisplayConfiguration(config)
        return result
    }
    let commit = CGCompleteDisplayConfiguration(config, .forSession)
    if commit != .success { CGCancelDisplayConfiguration(config) }
    return commit
}

struct DisplayIdentity: Codable, Equatable {
    let vendor: UInt32
    let model: UInt32
    let serial: UInt32

    init(_ id: CGDirectDisplayID) {
        vendor = CGDisplayVendorNumber(id)
        model = CGDisplayModelNumber(id)
        serial = CGDisplaySerialNumber(id)
    }
}

struct DisplayLayout: Codable {
    let main: CGDirectDisplayID
    let frames: [CGDirectDisplayID: CGRect]
    let identities: [CGDirectDisplayID: DisplayIdentity]

    var ids: Set<CGDirectDisplayID> { Set(frames.keys) }
    var orderedIDs: [CGDirectDisplayID] { [main] + ids.subtracting([main]).sorted() }

    init(main: CGDirectDisplayID, frames: [CGDirectDisplayID: CGRect]) {
        self.main = main
        self.frames = frames
        identities = Dictionary(uniqueKeysWithValues: frames.keys.map { ($0, DisplayIdentity($0)) })
    }

    func matchingIDs(in displayIDs: Set<CGDirectDisplayID>) -> [CGDirectDisplayID: CGDirectDisplayID] {
        var remaining = displayIDs
        var matched: [CGDirectDisplayID: CGDirectDisplayID] = [:]
        for id in orderedIDs {
            let candidates = remaining.filter { DisplayIdentity($0) == identities[id] }
            if let currentID = candidates.contains(id) ? id : candidates.min() {
                matched[id] = currentID
                remaining.remove(currentID)
            }
        }
        return matched
    }

    func resolvedActiveLayout() -> DisplayLayout? {
        let matched = matchingIDs(in: activeDisplays())
        guard matched.count == frames.count, let activeMain = matched[main] else { return nil }
        let activeFrames = Dictionary(uniqueKeysWithValues: matched.compactMap { id, currentID in
            frames[id].map { (currentID, $0) }
        })
        return DisplayLayout(main: activeMain, frames: activeFrames)
    }

    func matchesActiveLayout() -> Bool {
        CGMainDisplayID() == main && frames.allSatisfy { id, frame in
            CGDisplayIsActive(id) != 0 && CGDisplayBounds(id) == frame
        }
    }

    func placeDisplays(in config: CGDisplayConfigRef?) -> CGError {
        for id in orderedIDs {
            guard let frame = frames[id] else { return .illegalArgument }
            let result = CGConfigureDisplayOrigin(config, id, Int32(frame.minX), Int32(frame.minY))
            if result != .success { return result }
        }
        return .success
    }
}

func requestPhysicalDisplays(_ original: DisplayLayout) {
    guard let setDisplayEnabled else { return }
    let active = activeDisplays()
    let online = displayIDs(online: true).union(active)
    let connected = original.matchingIDs(in: active)
    let discovered = original.matchingIDs(in: online)
    let missing = original.orderedIDs.compactMap { id -> CGDirectDisplayID? in
        guard connected[id] == nil else { return nil }
        return discovered[id] ?? (online.contains(id) ? nil : id)
    }
    guard !missing.isEmpty else { return }

    func enable(_ ids: [CGDirectDisplayID]) -> CGError {
        configureDisplays { config in
            for id in ids {
                let result = setDisplayEnabled(config, id, true)
                if result != .success { return result }
            }
            return .success
        }
    }

    let batch = enable(missing)
    guard batch != .success else { return }
    guard missing.count > 1 else {
        NSLog("CoreGraphics could not reconnect display %u (error %d).", missing[0], batch.rawValue)
        return
    }
    // If one identifier went stale, still try to recover the other display.
    for id in missing {
        let result = enable([id])
        if result != .success {
            NSLog("CoreGraphics could not reconnect display %u (error %d).", id, result.rawValue)
        }
    }
}

func applyLayout(_ layout: DisplayLayout) -> Bool {
    if layout.matchesActiveLayout() { return true }
    guard waitUntil({
        layout.frames.allSatisfy { id, frame in CGDisplayBounds(id).size == frame.size }
    }) else { return false }
    return configureDisplays(layout.placeDisplays) == .success && waitUntil {
        layout.matchesActiveLayout()
    }
}

func restorePhysicalLayout(_ original: DisplayLayout) -> Bool {
    waitUntil({
        guard let resolved = original.resolvedActiveLayout(),
              resolved.frames.allSatisfy({ id, frame in CGDisplayBounds(id).size == frame.size })
        else { return false }
        if resolved.matchesActiveLayout() { return true }
        return configureDisplays(resolved.placeDisplays) == .success && waitUntil({
            original.resolvedActiveLayout()?.matchesActiveLayout() == true
        }, seconds: 1)
    }, seconds: 8)
}

let betterDisplayBundleID = "pro.betterdisplay.BetterDisplay"

func runningBetterDisplay() -> NSRunningApplication? {
    NSRunningApplication.runningApplications(withBundleIdentifier: betterDisplayBundleID)
        .first { kill($0.processIdentifier, 0) == 0 }
}

@discardableResult
func runDisplayCommand(_ executable: URL, _ arguments: [String], timeout: TimeInterval) -> Bool {
    let process = Process()
    process.executableURL = executable
    process.arguments = arguments
    process.standardOutput = FileHandle.nullDevice
    process.standardError = FileHandle.nullDevice
    do {
        try process.run()
    } catch {
        NSLog("Could not start %@: %@", executable.lastPathComponent, error.localizedDescription)
        return false
    }
    guard waitUntil({ !process.isRunning }, seconds: timeout) else {
        process.terminate()
        NSLog("%@ timed out while restoring the displays.", executable.lastPathComponent)
        return false
    }
    return process.terminationStatus == 0
}

@discardableResult
func resumeBetterDisplay(at path: String) -> Bool {
    if runningBetterDisplay() != nil { return true }
    return runDisplayCommand(URL(fileURLWithPath: "/usr/bin/open"), ["-g", "-j", path], timeout: 5)
}

final class DisplayWake {
    private var assertion: IOPMAssertionID = 0

    func request() {
        let result = IOPMAssertionDeclareUserActivity(
            "下班关屏 · 唤醒实体屏幕" as CFString, kIOPMUserActiveLocal, &assertion
        )
        if result != kIOReturnSuccess { NSLog("Could not request display wake (error %d).", result) }
    }

    deinit {
        if assertion != 0 { IOPMAssertionRelease(assertion) }
    }
}

func displaysAwake(_ original: DisplayLayout) -> Bool {
    original.resolvedActiveLayout()?.ids.allSatisfy { CGDisplayIsAsleep($0) == 0 } == true
}

func restoreDisplays(_ original: DisplayLayout, betterDisplayPath: String?, wake: DisplayWake) -> Bool {
    let allAwake = { displaysAwake(original) }
    wake.request()
    requestPhysicalDisplays(original)
    if let betterDisplayPath { resumeBetterDisplay(at: betterDisplayPath) }
    if waitUntil(allAwake, seconds: 3) { return true }

    wake.request()
    requestPhysicalDisplays(original)
    if waitUntil(allAwake, seconds: 3) { return true }

    if let path = betterDisplayPath ?? NSWorkspace.shared.urlForApplication(withBundleIdentifier: betterDisplayBundleID)?.path,
       resumeBetterDisplay(at: path),
       waitUntil({ runningBetterDisplay() != nil }, seconds: 4) {
        let cli = URL(fileURLWithPath: path).appendingPathComponent("Contents/MacOS/BetterDisplay")
        wake.request()
        NSLog("Requesting BetterDisplay reconnection for the remaining physical displays.")
        runDisplayCommand(cli, ["perform", "-connectAllDisplays"], timeout: 8)
        if waitUntil(allAwake, seconds: 5) { return true }
    }

    wake.request()
    requestPhysicalDisplays(original)
    return waitUntil(allAwake, seconds: 5)
}

func makeVirtualDisplay(number: Int, frame: CGRect) throws -> CGVirtualDisplay {
    guard frame.width > 0, frame.height > 0 else {
        throw DisplayFailure("无法读取第 \(number) 块屏幕的分辨率。")
    }

    let descriptor = CGVirtualDisplayDescriptor()
    descriptor.name = number == 1 ? "下班关屏 · 远程主屏" : "下班关屏 · 远程扩展屏 \(number - 1)"
    descriptor.queue = DispatchQueue.global(qos: .userInitiated)
    descriptor.maxPixelsWide = UInt32(frame.width)
    descriptor.maxPixelsHigh = UInt32(frame.height)
    descriptor.sizeInMillimeters = CGSize(width: 597, height: 336)
    descriptor.vendorID = 0xCAD3
    descriptor.productID = UInt32(number)
    descriptor.serialNum = UInt32(number)

    guard let display = autoreleasepool(invoking: { CGVirtualDisplay(descriptor: descriptor) }) else {
        throw DisplayFailure("无法创建第 \(number) 块远程屏幕。")
    }
    let settings = CGVirtualDisplaySettings()
    settings.hiDPI = false
    settings.modes = [
        CGVirtualDisplayMode(width: UInt(frame.width), height: UInt(frame.height), refreshRate: 60)
    ]
    guard autoreleasepool(invoking: { display.apply(settings) }) else {
        throw DisplayFailure("无法设置第 \(number) 块远程屏幕的分辨率。")
    }
    return display
}

final class RemoteDisplaySession {
    let original: DisplayLayout
    let remote: DisplayLayout
    private var virtualDisplays: [CGVirtualDisplay]
    private var betterDisplayPath: String?
    private var watchdog: Process?
    private var watchdogInput: FileHandle?
    private var displayAssertion: IOPMAssertionID = 0

    init() throws {
        guard setDisplayEnabled != nil, NSClassFromString("CGVirtualDisplay") != nil else {
            throw DisplayFailure("当前 macOS 版本无法创建远程关屏会话。")
        }
        let current = activeDisplays()
        let main = CGMainDisplayID()
        guard current.contains(main) else { throw DisplayFailure("未找到当前主屏幕。") }
        let layout = DisplayLayout(main: main, frames: Dictionary(uniqueKeysWithValues: current.map {
            ($0, CGDisplayBounds($0))
        }))
        var screens: [CGVirtualDisplay] = []
        var remoteFrames: [CGDirectDisplayID: CGRect] = [:]
        for (index, id) in layout.orderedIDs.enumerated() {
            guard let frame = layout.frames[id] else { throw DisplayFailure("无法读取屏幕排列。") }
            let screen = try makeVirtualDisplay(number: index + 1, frame: frame)
            screens.append(screen)
            remoteFrames[screen.displayID] = frame
        }
        guard remoteFrames.count == layout.frames.count, layout.ids.isDisjoint(with: remoteFrames.keys) else {
            throw DisplayFailure("系统未为每块远程屏幕分配独立的显示器。")
        }
        original = layout
        remote = DisplayLayout(main: screens[0].displayID, frames: remoteFrames)
        virtualDisplays = screens
    }

    func enter() throws {
        guard waitUntil({ activeDisplays() == original.ids.union(remote.ids) }) else {
            throw DisplayFailure("远程屏幕尚未全部就绪，或显示器配置发生了变化。")
        }
        guard let setDisplayEnabled else { throw DisplayFailure("无法切换显示器。") }
        let displayManager = runningBetterDisplay()
        if let displayManager {
            guard let path = displayManager.bundleURL?.path else {
                throw DisplayFailure("无法定位 BetterDisplay，无法在恢复实体屏后重新打开它。")
            }
            betterDisplayPath = path
        }
        try startWatchdog()

        // BetterDisplay reconnects physical screens by default when only virtual screens are active.
        if let displayManager {
            let pid = displayManager.processIdentifier
            guard displayManager.terminate(), waitUntil({ kill(pid, 0) == -1 && errno == ESRCH }) else {
                throw DisplayFailure("未能暂停 BetterDisplay 的显示器自动重连。")
            }
        }

        let result = configureDisplays { config in
            for originalID in original.orderedIDs {
                let change = setDisplayEnabled(config, originalID, false)
                if change != .success { return change }
            }
            return .success
        }
        guard result == .success,
              waitUntil({ activeDisplays() == remote.ids })
        else {
            throw DisplayFailure("未能切换到仅远程屏幕在线的状态（\(result.rawValue)）。")
        }
        guard applyLayout(remote), remote.ids.allSatisfy({ CGDisplayIsInMirrorSet($0) == 0 }) else {
            throw DisplayFailure("macOS 未能应用远程屏幕的排列。")
        }

        IOPMAssertionCreateWithName(
            kIOPMAssertionTypePreventUserIdleDisplaySleep as CFString,
            IOPMAssertionLevel(kIOPMAssertionLevelOn),
            "下班关屏 · 保持远程屏幕可用" as CFString,
            &displayAssertion
        )
    }

    func leave() -> (finished: Bool, warning: String?) {
        let wake = DisplayWake()
        guard watchdog == nil || restoreDisplays(original, betterDisplayPath: betterDisplayPath, wake: wake) else {
            let count = original.matchingIDs(in: activeDisplays()).count
            let status = count == 0 ? "macOS 暂未接回实体屏。" : "已接回 \(count) 块实体屏。"
            return (false, status + "虚拟屏仍可远程使用，可以按 F12 重试。")
        }
        virtualDisplays.removeAll()
        let virtualsGone = waitUntil { activeDisplays().isDisjoint(with: remote.ids) }
        let layoutRestored = restorePhysicalLayout(original)
        if watchdog != nil { wake.request() }
        watchdogInput?.closeFile()
        watchdogInput = nil
        watchdog = nil
        if displayAssertion != 0 {
            IOPMAssertionRelease(displayAssertion)
            displayAssertion = 0
        }
        let warning = virtualsGone && layoutRestored ? nil : "实体屏已接回，macOS 尚未恢复原来的显示排列。"
        return (true, warning)
    }

    private func startWatchdog() throws {
        let helper = Process()
        let lifetime = Pipe()
        let ready = Pipe()
        helper.executableURL = Bundle.main.executableURL
        let layout = try JSONEncoder().encode(original)
        helper.arguments = ["--restore-on-exit", String(decoding: layout, as: UTF8.self)]
            + [betterDisplayPath].compactMap { $0 }
        helper.standardInput = lifetime
        helper.standardOutput = ready
        try helper.run()
        guard ready.fileHandleForReading.readData(ofLength: 1) == Data([1]), helper.isRunning else {
            lifetime.fileHandleForWriting.closeFile()
            throw DisplayFailure("显示器恢复助手未能启动。")
        }
        watchdog = helper
        watchdogInput = lifetime.fileHandleForWriting
    }
}

func watchdogMain(_ arguments: ArraySlice<String>) -> Int32 {
    guard let layout = arguments.first,
          let original = try? JSONDecoder().decode(DisplayLayout.self, from: Data(layout.utf8)),
          original.ids.contains(original.main)
    else { return EXIT_FAILURE }
    FileHandle.standardOutput.write(Data([1]))
    _ = FileHandle.standardInput.readDataToEndOfFile()
    let betterDisplayPath = arguments.dropFirst().first
    if displaysAwake(original), original.resolvedActiveLayout()?.matchesActiveLayout() == true,
       betterDisplayPath == nil || runningBetterDisplay() != nil {
        return EXIT_SUCCESS
    }
    let wake = DisplayWake()
    return withExtendedLifetime(wake) {
        restoreDisplays(original, betterDisplayPath: betterDisplayPath, wake: wake)
            && restorePhysicalLayout(original) ? EXIT_SUCCESS : EXIT_FAILURE
    }
}

func consoleIsLocked() -> Bool {
    guard let session = CGSessionCopyCurrentDictionary() as? [String: Any] else { return false }
    return session["kCGSSessionOnConsoleKey"] as? Bool == true
        && session["CGSSessionScreenIsLocked"] as? Bool == true
}

func isPhysicalKeyboard(_ source: String) -> Bool {
    let prefix = "com.apple.iohideventsystem.queue.tickle serviceID:"
    guard source.hasPrefix(prefix), source.hasSuffix(" eventType:3"),
          let sourceID = source.dropFirst(prefix.count).split(separator: " ").first,
          let registryID = UInt64(sourceID, radix: 16)
    else { return false }

    let service = IOServiceGetMatchingService(kIOMainPortDefault, IORegistryEntryIDMatching(registryID))
    guard service != 0 else { return false }
    defer { IOObjectRelease(service) }

    func property(_ key: String) -> Any? {
        IORegistryEntryCreateCFProperty(service, key as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue()
    }
    guard (property("PrimaryUsagePage") as? NSNumber)?.intValue == 1,
          (property("PrimaryUsage") as? NSNumber)?.intValue == 6,
          let transport = property("Transport") as? String
    else { return false }
    return ["USB", "Bluetooth", "Bluetooth Low Energy", "SPI", "I2C"].contains(transport)
}

func recentPhysicalKeyboardActivity(since cutoff: Date) -> Date? {
    // Read the power manager's activity metadata only. Secure Input still owns all keystrokes.
    var table: Unmanaged<CFDictionary>?
    guard IOPMCopyAssertionsByProcess(&table) == kIOReturnSuccess,
          let assertions = table?.takeRetainedValue() as? [NSNumber: [[String: Any]]]
    else { return nil }

    return assertions.values.joined().compactMap { entry -> Date? in
        guard entry["Process Name"] as? String == "WindowServer",
              entry["AssertType"] as? String == "UserIsActive",
              let date = entry["AssertStartWhen"] as? Date, date > cutoff,
              let source = entry["AssertName"] as? String, isPhysicalKeyboard(source)
        else { return nil }
        return date
    }.max()
}

final class AfterWorkApp: NSObject, NSApplicationDelegate {
    private let worker = DispatchQueue(label: "local.display-sleep.configuration", qos: .userInitiated)
    private let isTrial: Bool
    private var session: RemoteDisplaySession?
    private var changing = false
    private var quitting = false
    private var hotKey: EventHotKeyRef?
    private var hotKeyHandler: EventHandlerRef?
    private var lockMonitor: Timer?
    private var lockObservedAt: Date?
    private var lastKeyboardWake: Date?

    init(isTrial: Bool) {
        self.isTrial = isTrial
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard installRestoreShortcut() else {
            showFailure("系统无法注册恢复快捷键 F12。")
            NSApp.terminate(nil)
            return
        }
        changing = true
        worker.async {
            var pending: RemoteDisplaySession?
            var failure: String?
            do {
                let created = try RemoteDisplaySession()
                pending = created
                try created.enter()
            } catch {
                failure = error.localizedDescription
                if pending?.leave().finished == true { pending = nil }
            }
            let configuredSession = pending
            let errorMessage = failure
            DispatchQueue.main.async {
                self.session = configuredSession
                self.changing = false
                if self.session != nil { self.startLockMonitor() }
                if let errorMessage {
                    if self.isTrial {
                        print(errorMessage)
                        exit(EXIT_FAILURE)
                    }
                    self.showFailure(errorMessage)
                    if self.session == nil { NSApp.terminate(nil) }
                } else if self.isTrial, let configuredSession {
                    let displays = configuredSession.remote.orderedIDs.map {
                        "\($0): \(CGDisplayBounds($0))"
                    }
                    print("Only extended virtual displays are active: \(displays). F12 registered.")
                    fflush(stdout)
                    DispatchQueue.main.asyncAfter(deadline: .now() + 22) {
                        self.restore(trigger: "trial timeout")
                    }
                }
            }
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        restore(trigger: "app reopened")
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard !changing else { return .terminateCancel }
        guard session != nil else { return .terminateNow }
        quitting = true
        restore(trigger: "app quit")
        return .terminateLater
    }

    private func startLockMonitor() {
        let timer = Timer(timeInterval: 0.5, repeats: true) { [weak self] _ in
            self?.pollLockedConsole()
        }
        timer.tolerance = 0.1
        RunLoop.main.add(timer, forMode: .common)
        lockMonitor = timer
    }

    private func pollLockedConsole() {
        guard consoleIsLocked() else {
            lockObservedAt = nil
            return
        }
        let now = Date()
        guard let lockedAt = lockObservedAt else {
            lockObservedAt = now
            return
        }

        // The lock shortcut itself must not immediately bring back the physical screens.
        let armedAt = lockedAt.addingTimeInterval(1.5)
        guard !changing, now > armedAt,
              let activity = recentPhysicalKeyboardActivity(since: max(armedAt, now.addingTimeInterval(-2))),
              lastKeyboardWake.map({ activity > $0 }) ?? true
        else { return }

        lastKeyboardWake = activity
        restore(trigger: "physical keyboard at locked console")
    }

    fileprivate func restore(trigger: String) {
        guard !changing, let session else { return }
        changing = true
        NSLog("Restoring physical displays (%@).", trigger)
        worker.async {
            let recovery = session.leave()
            DispatchQueue.main.async {
                self.changing = false
                if recovery.finished {
                    self.session = nil
                    self.lockMonitor?.invalidate()
                    self.lockMonitor = nil
                    NSLog("Physical displays restored; console locked: %@.", consoleIsLocked() ? "yes" : "no")
                    if self.isTrial {
                        if let warning = recovery.warning {
                            self.showFailure(warning)
                            exit(EXIT_FAILURE)
                        }
                        print("Original displays re-enabled.")
                        exit(EXIT_SUCCESS)
                    }
                    if let warning = recovery.warning { self.showFailure(warning) }
                    if self.quitting {
                        NSApp.reply(toApplicationShouldTerminate: true)
                    } else {
                        NSApp.terminate(nil)
                    }
                } else {
                    if self.quitting {
                        self.quitting = false
                        NSApp.reply(toApplicationShouldTerminate: false)
                    }
                    if let warning = recovery.warning { self.showFailure(warning) }
                    if self.isTrial { exit(EXIT_FAILURE) }
                }
            }
        }
    }

    private func installRestoreShortcut() -> Bool {
        let target = GetApplicationEventTarget()
        var event = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        let status = InstallEventHandler(target, { _, _, context in
            guard let context else { return OSStatus(eventNotHandledErr) }
            Unmanaged<AfterWorkApp>.fromOpaque(context).takeUnretainedValue().restore(trigger: "F12")
            return noErr
        }, 1, &event, Unmanaged.passUnretained(self).toOpaque(), &hotKeyHandler)
        guard status == noErr else { return false }
        let hotKeyID = EventHotKeyID(signature: 0x44534C50, id: 1)
        return RegisterEventHotKey(
            UInt32(kVK_F12), 0, hotKeyID, target, UInt32(kEventHotKeyExclusive), &hotKey
        ) == noErr
    }

    private func showFailure(_ detail: String) {
        if isTrial {
            fputs(detail + "\n", stderr)
            return
        }
        NSApp.activate()
        let alert = NSAlert()
        alert.messageText = "下班关屏"
        alert.informativeText = detail
        alert.alertStyle = .warning
        alert.addButton(withTitle: "好")
        alert.runModal()
    }
}

let arguments = CommandLine.arguments.dropFirst()
switch arguments.first {
case "--restore-on-exit":
    exit(watchdogMain(arguments.dropFirst()))
case "--check":
    let displays = activeDisplays()
    let supported = setDisplayEnabled != nil && NSClassFromString("CGVirtualDisplay") != nil
    print("Display APIs available: \(supported); active displays: \(displays.sorted())")
    exit(supported && !displays.isEmpty ? EXIT_SUCCESS : EXIT_FAILURE)
case "--probe":
    let start = activeDisplays()
    let result: Int32 = autoreleasepool {
        do {
            let trial = try RemoteDisplaySession()
            let virtuals = trial.remote.ids
            guard waitUntil({ activeDisplays() == start.union(virtuals) }) else { return EXIT_FAILURE }
            print("Virtual displays \(virtuals.sorted()) are active alongside \(start.sorted()).")
            return EXIT_SUCCESS
        } catch {
            print(error.localizedDescription)
            return EXIT_FAILURE
        }
    }
    let restored = waitUntil({ activeDisplays() == start })
    print("Original display layout restored: \(restored).")
    exit(restored ? result : EXIT_FAILURE)
default:
    let app = NSApplication.shared
    let delegate = AfterWorkApp(isTrial: arguments.first == "--trial")
    app.delegate = delegate
    withExtendedLifetime(delegate) { app.run() }
}
