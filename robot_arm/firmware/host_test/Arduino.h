// PC에서 펌웨어를 시험하기 위한 가짜 Arduino.h (아두이노에 올릴 때는 안 씀)
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <math.h>
#include <deque>

typedef uint8_t byte;
#define F(s) (s)
#define HIGH 1
#define LOW 0
#define OUTPUT 1
#define LED_BUILTIN 13

extern uint32_t g_ms;
extern FILE* g_ser;   // 펌웨어가 Serial로 보내는 글자
extern FILE* g_dbg;   // 가짜 서보/LED 기록
inline uint32_t millis() { return g_ms; }
void pinMode(uint8_t pin, uint8_t mode);
void digitalWrite(uint8_t pin, uint8_t val);

struct MockSerial {
  std::deque<uint8_t> rx;
  void begin(long) {}
  int available() { return (int)rx.size(); }
  int read() {
    if (rx.empty()) return -1;
    int b = rx.front();
    rx.pop_front();
    return b;
  }
  void print(const char* s) { fputs(s, g_ser); }
  void print(char c) { fputc(c, g_ser); }
  void print(unsigned char v) { fprintf(g_ser, "%u", (unsigned)v); }
  void print(int v) { fprintf(g_ser, "%d", v); }
  void print(unsigned int v) { fprintf(g_ser, "%u", v); }
  void print(long v) { fprintf(g_ser, "%ld", v); }
  void print(unsigned long v) { fprintf(g_ser, "%lu", v); }
  void println() { fputs("\r\n", g_ser); }
};
extern MockSerial Serial;
