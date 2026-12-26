/* Universal macOS app entry point. Use only the matching embedded CPython. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if defined(__arm64__) || defined(__aarch64__)
#define CPU "arm64"
#elif defined(__x86_64__)
#define CPU "x86_64"
#else
#error Unsupported Mac architecture
#endif

static void check(PyStatus status) {
    if (PyStatus_Exception(status)) Py_ExitStatusException(status);
}

int main(int argc, char **argv) {
    char executable[PATH_MAX], path[PATH_MAX], home[PATH_MAX], script[PATH_MAX];
    uint32_t capacity = sizeof(path);
    if (_NSGetExecutablePath(path, &capacity) || !realpath(path, executable)) return 1;
    const char *leaf = strrchr(executable, '/');
    if (!leaf) return 1;
    int len = (int)(leaf - executable);
    if (snprintf(home, sizeof(home), "%.*s/../Resources/runtime/" CPU, len, executable) >= PATH_MAX ||
        snprintf(script, sizeof(script), "%.*s/../Resources/mac_service.py", len, executable) >= PATH_MAX)
        return 1;

    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.write_bytecode = 0;
    config.site_import = 0;
    check(PyConfig_SetBytesString(&config, &config.home, home));
    check(PyConfig_SetBytesString(&config, &config.program_name, executable));
    check(PyConfig_SetBytesString(&config, &config.run_filename, script));
    int worker = argc == 2 && (strcmp(argv[1], "--self-test") == 0 || strcmp(argv[1], "--serve") == 0);
    char *args[] = {script, worker ? argv[1] : NULL, NULL};
    check(PyConfig_SetBytesArgv(&config, worker ? 2 : 1, args));
    check(Py_InitializeFromConfig(&config));
    PyConfig_Clear(&config);
    return Py_RunMain();
}
