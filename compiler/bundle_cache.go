package main

import (
	"crypto/rand"
	"encoding/binary"
	"os"
	"path/filepath"
	"regexp"
	"time"

	"golang.org/x/sys/unix"
)

var cacheOrder = binary.LittleEndian

// Pin both levels below the user's cache directory. Never follow a symlink
// into a different tree, even if a directory is replaced during cleanup.
func openCacheDir(parent int, name string) *os.File {
	fd, err := unix.Openat(parent, name, unix.O_DIRECTORY|unix.O_RDONLY|unix.O_NOFOLLOW|unix.O_CLOEXEC, 0)
	if err != nil {
		return nil
	}
	return os.NewFile(uintptr(fd), name)
}

func prepareCache(base, build string) *os.File {
	rootPath := filepath.Join(base, "bloodtest")
	if os.MkdirAll(rootPath, 0700) != nil {
		return nil
	}
	root := openCacheDir(unix.AT_FDCWD, rootPath)
	if root == nil {
		return nil
	}
	defer root.Close()
	fd := int(root.Fd())
	if dir := openCacheDir(fd, build); dir != nil {
		return dir
	}
	if err := unix.Mkdirat(fd, build, 0700); err == nil {
		cleanOldBuilds(root, build)
	} else if err != unix.EEXIST {
		return nil
	}
	return openCacheDir(fd, build)
}

func cleanOldBuilds(root *os.File, current string) {
	buildName := regexp.MustCompile(`^[0-9a-f]{16}$`)
	fileName := regexp.MustCompile(`^[0-9a-f]{64}$`)
	builds, _ := root.Readdirnames(-1)
	for _, name := range builds {
		if name == current || !buildName.MatchString(name) {
			continue
		}
		dir := openCacheDir(int(root.Fd()), name)
		if dir == nil {
			continue
		}
		if info, err := dir.Stat(); err == nil && time.Since(info.ModTime()) > 30*24*time.Hour {
			files, _ := dir.Readdirnames(-1)
			for _, file := range files {
				var st unix.Stat_t
				if fileName.MatchString(file) && unix.Fstatat(int(dir.Fd()), file, &st, unix.AT_SYMLINK_NOFOLLOW) == nil && st.Mode&unix.S_IFMT == unix.S_IFREG {
					unix.Unlinkat(int(dir.Fd()), file, 0)
				}
			}
			// Only an empty directory can be removed. Leave unknown files alone.
			unix.Unlinkat(int(root.Fd()), name, unix.AT_REMOVEDIR)
		}
		dir.Close()
	}
}

// Cap allocations even if a damaged entry is a large sparse file.
const maxCacheSize = 256 << 20

func readCache(dir *os.File, name string) []byte {
	fd, err := unix.Openat(int(dir.Fd()), name, unix.O_RDONLY|unix.O_NOFOLLOW|unix.O_NONBLOCK|unix.O_CLOEXEC, 0)
	if err != nil {
		return nil
	}
	defer unix.Close(fd)
	var st unix.Stat_t
	if unix.Fstat(fd, &st) != nil || st.Mode&unix.S_IFMT != unix.S_IFREG || st.Size <= 0 || st.Size > maxCacheSize {
		return nil
	}
	data := make([]byte, st.Size)
	for buf := data; len(buf) > 0; {
		n, err := unix.Read(fd, buf)
		if err != nil || n == 0 {
			return nil
		}
		buf = buf[n:]
	}
	return data
}

func writeCache(dir *os.File, name string, data []byte) {
	tmp := "new-" + rand.Text()
	parent := int(dir.Fd())
	fd, err := unix.Openat(parent, tmp, unix.O_WRONLY|unix.O_CREAT|unix.O_EXCL|unix.O_CLOEXEC, 0600)
	if err != nil {
		return
	}
	defer unix.Unlinkat(parent, tmp, 0)
	f := os.NewFile(uintptr(fd), tmp)
	_, err = f.Write(data)
	if f.Close() == nil && err == nil {
		unix.Renameat(parent, tmp, parent, name)
	}
}
