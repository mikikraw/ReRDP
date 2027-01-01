/* Experimental. NVIDIA's driver sends each frame to Xvnc with writev() straight from uncached driver
 * memory, which the kernel reads very slowly. Read it with SSE4.1 streaming loads first.
 * Build: tools/build-nvidia-fast-present.sh. Preloaded into Cordial only, when the user turns it on. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <smmintrin.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/uio.h>

#define CHUNK (256 * 1024)
#define BIG (64 * 1024)
#define MAX_IOV 16

typedef ssize_t (*writev_fn)(int, const struct iovec *, int);

static int is_local_stream(int fd)
{
    int domain = 0, type = 0, saved = errno;
    socklen_t a = sizeof(domain), b = sizeof(type);
    int ok = !getsockopt(fd, SOL_SOCKET, SO_DOMAIN, &domain, &a) && domain == AF_UNIX &&
             !getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &b) && type == SOCK_STREAM;
    errno = saved;
    return ok;
}

__attribute__((target("sse4.1")))
static void stream_copy(char *dst, const char *src, size_t size)
{
    _mm_mfence();
    for (size_t p = 0; p < size; p += 64) {
        __m128i *s = (__m128i *)(src + p), *d = (__m128i *)(dst + p);
        __m128i a = _mm_stream_load_si128(s), b = _mm_stream_load_si128(s + 1);
        __m128i c = _mm_stream_load_si128(s + 2), e = _mm_stream_load_si128(s + 3);
        _mm_store_si128(d, a);
        _mm_store_si128(d + 1, b);
        _mm_store_si128(d + 2, c);
        _mm_store_si128(d + 3, e);
    }
}

ssize_t writev(int fd, const struct iovec *iov, int count)
{
    static writev_fn real;
    /* Heap, not thread-local storage: a large TLS block would come out of every thread's stack. */
    static __thread char *buffer;
    writev_fn next = __atomic_load_n(&real, __ATOMIC_ACQUIRE);
    int big = 0;

    if (!next) {
        next = (writev_fn)dlsym(RTLD_NEXT, "writev");
        __atomic_store_n(&real, next, __ATOMIC_RELEASE);
    }
    while (big < count && iov[big].iov_len < BIG)
        big++;
    if (big >= count || big >= MAX_IOV || !__builtin_cpu_supports("sse4.1") || !is_local_stream(fd))
        return next(fd, iov, count);
    if (!buffer) {
        int saved = errno;
        buffer = aligned_alloc(64, CHUNK);
        errno = saved;
        if (!buffer)
            return next(fd, iov, count);
    }

    struct iovec out[MAX_IOV];
    const char *src = iov[big].iov_base;
    size_t offset = (uintptr_t)src & 63, size = iov[big].iov_len;
    if (size > CHUNK - offset)
        size = CHUNK - offset;
    /* Whole 64-byte lines only, so nothing outside the caller's cache lines is read. */
    size_t whole = (offset + size) & ~(size_t)63;
    stream_copy(buffer, src - offset, whole);
    memcpy(buffer + whole, src - offset + whole, offset + size - whole);
    memcpy(out, iov, big * sizeof(*iov));
    out[big].iov_base = buffer + offset;
    out[big].iov_len = size;
    /* A short write is legal on a stream socket; the caller sends the rest with its next call. */
    return next(fd, out, big + 1);
}
