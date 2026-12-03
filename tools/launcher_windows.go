// DeskOff's portable Windows launcher uses the interpreter shipped alongside it.
package main

import (
	"bufio"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
)

func run() error {
	executable, err := os.Executable()
	if err != nil {
		return err
	}
	dir := filepath.Dir(executable)
	args := append([]string{filepath.Join(dir, "deskoff.pyz")}, os.Args[1:]...)
	cmd := exec.Command(filepath.Join(dir, "runtime", "python.exe"), args...)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	cmd.Env = append(os.Environ(), "DESKOFF_LAUNCHER_PID="+strconv.Itoa(os.Getpid()))
	return cmd.Run()
}

func main() {
	if err := run(); err != nil {
		var status *exec.ExitError
		code := 1
		if errors.As(err, &status) {
			code = status.ExitCode()
		} else {
			fmt.Fprintln(os.Stderr, err)
		}
		if len(os.Args) == 1 {
			fmt.Fprintln(os.Stderr, "按回车关闭窗口。")
			bufio.NewReader(os.Stdin).ReadString('\n')
		}
		os.Exit(code)
	}
}
