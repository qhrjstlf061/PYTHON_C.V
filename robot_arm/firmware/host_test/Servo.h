// 가짜 Servo.h: 서보에 보낸 값을 글자로 찍음
//   #w i us t   : attach 전에 값 설정      #A i pin min max t : 켬
//   #W i us t   : 켠 뒤 값이 바뀜          #D i t             : 끔 (펌웨어는 절대 안 해야 함)
#pragma once
#include "Arduino.h"

class Servo {
 public:
  Servo() : idx(count++) {}
  uint8_t attach(int pin, int mn, int mx) {
    att = true;
    fprintf(g_dbg, "#A %d %d %d %d %u\n", idx, pin, mn, mx, g_ms);
    return (uint8_t)idx;
  }
  void detach() {
    att = false;
    fprintf(g_dbg, "#D %d %u\n", idx, g_ms);
  }
  void writeMicroseconds(int v) {
    if (!att) fprintf(g_dbg, "#w %d %d %u\n", idx, v, g_ms);
    else if (v != last) fprintf(g_dbg, "#W %d %d %u\n", idx, v, g_ms);
    last = v;
  }
  bool attached() { return att; }

 private:
  int idx;
  bool att = false;
  int last = -1;
  static int count;
};
