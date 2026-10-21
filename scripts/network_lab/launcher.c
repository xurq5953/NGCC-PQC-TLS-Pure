#define _GNU_SOURCE
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Root-owned launcher: only the reviewed fixed script, never caller commands. */
int main(int argc, char **argv) {
    const char *script = "/usr/local/libexec/ngcc-network-lab/helper.sh";
    struct stat info;
    if (getuid() != 1000 || geteuid() != 0 || argc < 2 || argc > 5 || lstat(script, &info) != 0 || !S_ISREG(info.st_mode) || info.st_uid != 0 || (info.st_mode & 022) || info.st_nlink != 1) return 126;
    for (int i = 1; i < argc; i++) {
        if (strlen(argv[i]) > 64) return 126;
        for (const char *p = argv[i]; *p; p++) if (!((*p >= 'a' && *p <= 'z') || (*p >= '0' && *p <= '9') || *p == '-')) return 126;
    }
    if (clearenv() != 0) return 126;
    if (setenv("PATH", "/usr/sbin:/usr/bin:/sbin:/bin", 1) || setenv("LANG", "C.UTF-8", 1) || setenv("HOME", "/home/xurq", 1)) return 126;
    char *args[10] = {"bash", "-p", (char *)script, NULL};
    for (int i = 1; i < argc; i++) args[i + 2] = argv[i];
    execv("/bin/bash", args);
    perror("fixed network helper");
    return 126;
}
