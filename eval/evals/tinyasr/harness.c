/* Tiny C harness for the tinyasr C API (eval/evals/tinyasr/probe.py builds it).
 *
 *   harness file   ASR.tzf VAD.onnx PCM.f32 LANG BEAM   whole-file transcription
 *   harness stream ASR.tzf VAD.onnx PCM.f32 BEAM        streaming session, 100 ms pushes
 *
 * PCM is raw little-endian float32, 16 kHz mono. Output lines:
 *   version N
 *   langs K: a b c
 *   piece [json words]        (file mode)
 *   event [json events]       (stream mode, only lines carrying words are summarized by the probe)
 *   finish [json events]
 *   lang X
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "tinyasr.h"

static void *slurp(const char *p, size_t *n) {
  FILE *f = fopen(p, "rb");
  if (!f) return NULL;
  fseek(f, 0, SEEK_END);
  long L = ftell(f);
  fseek(f, 0, SEEK_SET);
  void *b = malloc(L > 0 ? (size_t)L : 1);
  if (!b || fread(b, 1, (size_t)L, f) != (size_t)L) { fclose(f); free(b); return NULL; }
  fclose(f);
  *n = (size_t)L;
  return b;
}

static void print_langs(const tinyasr_models *m) {
  unsigned k = tinyasr_lang_count(m);
  printf("langs %u:", k);
  for (unsigned i = 0; i < k; i++) {
    const char *lang = tinyasr_lang(m, i);
    printf(" %s", lang ? lang : "");
  }
  printf("\n");
}

int main(int argc, char **argv) {
  if (argc < 2 || (strcmp(argv[1], "file") != 0 && strcmp(argv[1], "stream") != 0)) {
    fprintf(stderr, "usage: harness file|stream asr vad pcm ...\n");
    return 2;
  }
  int stream = strcmp(argv[1], "stream") == 0;
  if (argc < 6) { fprintf(stderr, "usage: harness file|stream asr vad pcm ...\n"); return 2; }
  char err[512] = {0};
  printf("version %u\n", tinyasr_version());
  tinyasr_models *m = tinyasr_load_file(argv[2], argv[3], err, sizeof err);
  if (!m) { fprintf(stderr, "load failed: %s\n", err); return 3; }
  print_langs(m);
  size_t n = 0;
  float *pcm = slurp(argv[4], &n);
  if (!pcm) { fprintf(stderr, "cannot read pcm\n"); tinyasr_free(m); return 4; }
  n /= sizeof(float);
  if (stream) {
    unsigned beam = (unsigned)atoi(argv[5]);
    tinyasr_session *s = tinyasr_session_new(m, "en", NULL, beam, 0, err, sizeof err);
    if (!s) { fprintf(stderr, "session_new failed: %s\n", err); return 5; }
    size_t chunk = 1600;
    for (size_t i = 0; i < n; i += chunk) {
      size_t k = (n - i < chunk) ? n - i : chunk;
      const char *j = tinyasr_session_push(s, pcm + i, k);
      if (j && strstr(j, "\"commit\"")) printf("event %s\n", j);
    }
    const char *j = tinyasr_session_finish(s);
    printf("finish %s\n", j ? j : "[]");
    const char *l = tinyasr_session_lang(s);
    printf("lang %s\n", l ? l : "");
    tinyasr_session_free(s);
  } else {
    if (argc < 7) { fprintf(stderr, "usage: harness file asr vad pcm lang beam\n"); return 2; }
    unsigned beam = (unsigned)atoi(argv[6]);
    tinyasr_file *f = tinyasr_file_new(m, argv[5], beam, err, sizeof err);
    if (!f) { fprintf(stderr, "file_new failed: %s\n", err); tinyasr_free(m); return 5; }
    tinyasr_file_push(f, pcm, n);
    const char *j;
    while ((j = tinyasr_file_next(f))) printf("piece %s\n", j);
    tinyasr_file_finish(f);
    while ((j = tinyasr_file_next(f))) printf("piece %s\n", j);
    const char *l = tinyasr_file_lang(f);
    printf("lang %s\n", l ? l : "");
    tinyasr_file_free(f);
  }
  tinyasr_free(m);
  free(pcm);
  return 0;
}
