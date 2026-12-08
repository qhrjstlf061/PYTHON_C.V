// 펌웨어(robot_arm.ino)를 PC에서 돌리는 시험 프로그램.
//
// 대본 모드 (run_host_test.py):  시간을 1ms씩 흘림. 입력 한 줄씩
//   B ff fe 05 dc ...  = 받은 바이트        W 20 = 20ms 진행 (1ms마다 loop())
//   출력: Serial 글자 + 가짜 서보/LED 기록 (#A #w #W #D #L), 모두 stdout
// 실시간 모드 (--live):  stdin/stdout을 시리얼 포트처럼 씀 (가짜 아두이노, check_firmware.py --fake)
//   실제 시계로 돌고, 서보/LED 기록은 stderr
#include <stdlib.h>
#include <string.h>
#include <poll.h>
#include <time.h>
#include <unistd.h>
#include "Arduino.h"
#include "Servo.h"

uint32_t g_ms = 0;
FILE* g_ser = stdout;
FILE* g_dbg = stdout;
MockSerial Serial;
int Servo::count = 0;
static int ledState = -1;

void pinMode(uint8_t, uint8_t) {}
void digitalWrite(uint8_t pin, uint8_t v) {
  if (pin == LED_BUILTIN && v != ledState) {
    ledState = v;
    fprintf(g_dbg, "#L %d %u\n", v, g_ms);
  }
}

#include "robot_arm.ino"

static uint32_t clockMs(const timespec& t0) {
  timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return (uint32_t)((t.tv_sec - t0.tv_sec) * 1000 + (t.tv_nsec - t0.tv_nsec) / 1000000);
}

static int live() {
  g_dbg = stderr;
  timespec t0;
  clock_gettime(CLOCK_MONOTONIC, &t0);
  setup();
  fflush(g_ser);
  for (;;) {
    pollfd pfd = {0, POLLIN, 0};
    if (poll(&pfd, 1, 1) > 0) {
      if (pfd.revents & (POLLHUP | POLLERR)) return 0;
      uint8_t buf[256];
      ssize_t n = read(0, buf, sizeof buf);
      if (n <= 0) return 0;
      for (ssize_t k = 0; k < n; k++) Serial.rx.push_back(buf[k]);
    }
    g_ms = clockMs(t0);
    loop();
    fflush(g_ser);
    fflush(g_dbg);
  }
}

int main(int argc, char** argv) {
  if (argc > 1 && strcmp(argv[1], "--live") == 0) return live();
  setup();
  static char line[1 << 16];
  while (fgets(line, sizeof line, stdin)) {
    if (line[0] == 'B') {
      char* p = line + 1;
      char* end;
      for (;;) {
        long b = strtol(p, &end, 16);
        if (end == p) break;
        Serial.rx.push_back((uint8_t)b);
        p = end;
      }
    } else if (line[0] == 'W') {
      long n = atol(line + 1);
      for (long k = 0; k < n; k++) {
        g_ms++;
        loop();
      }
    }
  }
  printf("#END %u\n", g_ms);
  return 0;
}
