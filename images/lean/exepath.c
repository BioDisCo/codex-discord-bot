/* Linux compatibility for Lean under a sandbox that deliberately hides procfs.
 * No filesystem or namespace permissions are changed. Only readlink of the
 * calling process's own executable is emulated, and only for the immutable
 * installed Lean toolchain. Other readlink calls remain normal syscalls.
 *
 * The kernel supplies AT_EXECFN at execve time. The entrypoint always invokes
 * Lean/Lake using an absolute path; no /proc access or external process lookup
 * is necessary. A relative or unrecognized path is deliberately not emulated.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/auxv.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <unistd.h>

static ssize_t own_executable(const char *path, char *buf, size_t size, int error)
{
    static const char prefix[] = "/opt/elan/toolchains/";
    if ((error != ENOENT && error != EACCES && error != ENOTDIR && error != EPERM) ||
        strcmp(path, "/proc/self/exe") != 0) {
        errno = error;
        return -1;
    }
    const char *execfn = (const char *)getauxval(AT_EXECFN);
    if (execfn == NULL || strncmp(execfn, prefix, sizeof(prefix)-1) != 0) {
        errno = error;
        return -1;
    }
    char *resolved = realpath(execfn, NULL);
    if (resolved == NULL || strncmp(resolved, prefix, sizeof(prefix)-1) != 0) {
        free(resolved);
        errno = error;
        return -1;
    }
    if (size == 0) {
        free(resolved);
        errno = EINVAL;
        return -1;
    }
    size_t n = strlen(resolved);
    if (n > size) n = size;
    memcpy(buf, resolved, n); /* readlink deliberately does not append NUL. */
    free(resolved);
    return (ssize_t)n;
}

ssize_t readlinkat(int dirfd, const char *path, char *buf, size_t size)
{
    ssize_t n = syscall(SYS_readlinkat, dirfd, path, buf, size);
    if (n >= 0) return n;
    return own_executable(path, buf, size, errno);
}

ssize_t readlink(const char *path, char *buf, size_t size)
{
    return readlinkat(AT_FDCWD, path, buf, size);
}

/* glibc's fortified variants may be used by release builds. Preserve their
 * bounds checks before delegating to the same narrowly scoped fallback. */
ssize_t __readlink_chk(const char *path, char *buf, size_t size, size_t bufsize)
{
    if (size > bufsize) abort();
    return readlink(path, buf, size);
}

ssize_t __readlinkat_chk(int dirfd, const char *path, char *buf, size_t size, size_t bufsize)
{
    if (size > bufsize) abort();
    return readlinkat(dirfd, path, buf, size);
}
