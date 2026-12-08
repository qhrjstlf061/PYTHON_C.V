/*
  로봇팔 펌웨어 (아두이노 우노 + 센서 쉴드 V5.0)

  PC 프로그램(sim/run_cv.py --real, sim/run_keyboard.py --real)이 1초에 50번 서보 6개의
  목표 펄스를 보내면, 시뮬레이션과 똑같은 계산(common/motion.py)으로 부드럽게 다듬어서
  서보에 내보냅니다. 통신 형식은 common/protocol.py 참고.

  업로드: 아두이노 IDE에서 이 파일을 열고 보드 "Arduino Uno", 포트 선택 후 업로드.
          (config.h는 python firmware/export_config.py 가 config.py 값으로 만듦)

  안전 동작
    - 첫 신호가 오기 전에는 서보에 아무 신호도 안 보냄 (전원을 켜도 팔이 안 움직임)
    - 첫 신호가 오면 서보를 하나씩 0.3초 간격으로 켬 (베이스 -> 어깨 -> ... -> 그리퍼)
      6개가 한꺼번에 움직이며 전류를 확 끌어가지 않게
    - 관절별 허용 범위 밖의 값은 잘라서 씀. 합계가 틀리거나 말이 안 되는 값이면 묶음을 버림
    - 신호가 0.5초 끊기면: 마지막 자세 그대로 멈춤. 그리퍼도 계속 쥐고 있음
      (힘을 빼면 팔이 처지고 블록이 떨어지니까 절대 힘을 빼지 않음. 혼자 대기 자세로 가지도 않음)
      신호가 다시 오면 그 자리에서 부드럽게 이어서 움직임

  L LED (13번)
    천천히 깜빡임 : PC 신호 기다리는 중 (서보 꺼짐)
    계속 켜짐     : 정상 동작
    빠르게 깜빡임 : 신호 끊김, 그 자세 그대로 멈춰 있음

  배선: 서보는 쉴드 3 5 6 9 10 11 칸 (베이스, 어깨, 팔꿈치, 손목 상하, 손목 회전, 그리퍼)
        서보 전원은 SMPS(5V) -> 쉴드 파란 단자대. USB로는 서보를 못 돌림.
*/
#include <Servo.h>
#include <math.h>
#include "config.h"

enum State : uint8_t { ST_WAIT, ST_RUN, ST_LOST };

Servo servo[N_JOINTS];
int target[N_JOINTS];          // PC가 보낸 목표 (범위로 자른 값)
float pos[N_JOINTS];           // 다듬은 현재 값
float vel[N_JOINTS];
uint8_t nAttached = 0;         // 앞에서부터 몇 개 켰는지

State state = ST_WAIT;
uint32_t lastRxMs = 0, lastTickMs = 0, lastStatusMs = 0, nextAttachMs = 0;
uint32_t rxCount = 0, badCount = 0, lostCount = 0;
bool echo = false;
bool ledOn = false;

// ---------------- 동작 다듬기 (common/motion.py AxisShaper 와 같은 계산) ----------------
const float TIE_EPS = 1e-3f;   // float/double 반올림 차이로 경계에서 갈리지 않게 (motion.py와 같음)

void shapeAxis(uint8_t i) {
  const float dt = CTRL_DT;
  float t = (float)target[i];
  float err = t - pos[i];
  if (fabsf(err) <= SNAP_US + TIE_EPS && fabsf(vel[i]) <= MAX_ACC_US * dt + TIE_EPS) {
    pos[i] = t;
    vel[i] = 0.0f;
    return;
  }
  // 남은 거리 안에서 멈출 수 있는 최대 속도
  float vStop = sqrtf(2.0f * MAX_ACC_US * fabsf(err));
  float vDes = vStop < MAX_VEL_US ? vStop : MAX_VEL_US;
  if (err < 0) vDes = -vDes;
  float dv = MAX_ACC_US * dt;
  float v = vel[i];
  if (vDes > v + dv) v = v + dv;
  else if (vDes < v - dv) v = v - dv;
  else v = vDes;
  vel[i] = v;
  float step = v * dt;
  if (fabsf(step) >= fabsf(err) - TIE_EPS) {   // 목표를 넘어가지 않게
    step = err;
    vel[i] = 0.0f;
  }
  pos[i] += step;
}

int outUs(uint8_t i) {
  return (int)(pos[i] + 0.5f);
}

// ---------------- 서보 켜기 ----------------
void attachOne(uint8_t i) {
  int us = outUs(i);
  servo[i].writeMicroseconds(us);              // 켜지는 순간 엉뚱한 곳으로 튀지 않게 값부터
  servo[i].attach(PINS[i], US_MIN, US_MAX);
  servo[i].writeMicroseconds(us);              // attach 뒤 범위 설정이 바뀌어서 한 번 더
}

// ---------------- 받은 묶음 처리 ----------------
uint8_t pState = 0, pIdx = 0, pCmd = 0;
uint8_t pBuf[12];

void printLine(const char* head) {
  Serial.print(head);
  Serial.print(F(" " FW_NAME " v"));
  Serial.print(FW_VERSION);
  Serial.print(F(" cfg=" CONFIG_ID));
  Serial.println();
}

void onPacket(uint8_t sum, uint32_t now) {
  uint8_t s = 0;
  for (uint8_t k = 0; k < 12; k++) s += pBuf[k];
  if (s != sum) {
    badCount++;
    return;
  }
  int v[N_JOINTS];
  for (uint8_t i = 0; i < N_JOINTS; i++) {
    v[i] = ((int)pBuf[2 * i] << 8) | pBuf[2 * i + 1];
    if (v[i] < US_MIN || v[i] > US_MAX) {      // 말이 안 되는 값: 묶음 전체를 버림
      badCount++;
      return;
    }
  }
  for (uint8_t i = 0; i < N_JOINTS; i++) {
    int u = v[i];
    if (u < US_LO[i]) u = US_LO[i];
    if (u > US_HI[i]) u = US_HI[i];
    target[i] = u;
  }
  rxCount++;
  lastRxMs = now;
  if (state == ST_WAIT) {                      // 첫 신호: 다듬기를 목표에서 시작, 서보는 하나씩 켬
    for (uint8_t i = 0; i < N_JOINTS; i++) {
      pos[i] = (float)target[i];
      vel[i] = 0.0f;
    }
    nextAttachMs = now;
    state = ST_RUN;
  } else if (state == ST_LOST) {
    state = ST_RUN;                            // 지금 자리에서 이어서 움직임
  }
}

void onCommand(uint8_t c) {
  if (c == 'E') echo = true;
  else if (c == 'e') echo = false;
  else if (c == '?') printLine("INFO");
}

// 묶음:  FF FE  데이터 12바이트  합계      명령:  FF FD  명령  명령
void feed(uint8_t b, uint32_t now) {
  switch (pState) {
    case 0:
      if (b == 0xFF) pState = 1;
      break;
    case 1:
      if (b == 0xFE) {
        pState = 2;
        pIdx = 0;
      } else if (b == 0xFD) {
        pState = 4;
      } else if (b != 0xFF) {
        pState = 0;
      }
      break;
    case 2:
      pBuf[pIdx++] = b;
      if (pIdx == 12) pState = 3;
      break;
    case 3:
      pState = 0;
      onPacket(b, now);
      break;
    case 4:
      pCmd = b;
      pState = 5;
      break;
    case 5:
      pState = 0;
      if (b == pCmd) onCommand(pCmd);
      else badCount++;
      break;
  }
}

// ---------------- 20ms마다 ----------------
void tick(uint32_t now) {
  if (state == ST_WAIT) return;                // 첫 신호 전에는 서보 신호 없음
  if (state == ST_RUN && (uint32_t)(now - lastRxMs) > LINK_TIMEOUT_MS) {
    state = ST_LOST;                           // 목표는 그대로 두고 힘도 안 뺌 = 그 자세로 멈춤
    lostCount++;
  }
  for (uint8_t i = 0; i < N_JOINTS; i++) shapeAxis(i);
  if (nAttached < N_JOINTS && (int32_t)(now - nextAttachMs) >= 0) {
    attachOne(nAttached);
    nAttached++;
    nextAttachMs = now + ATTACH_GAP_MS;
  }
  for (uint8_t i = 0; i < nAttached; i++) servo[i].writeMicroseconds(outUs(i));
  if (echo) {
    Serial.print('E');
    for (uint8_t i = 0; i < N_JOINTS; i++) {
      Serial.print(' ');
      Serial.print(target[i]);
    }
    for (uint8_t i = 0; i < N_JOINTS; i++) {
      Serial.print(' ');
      Serial.print(outUs(i));
    }
    Serial.println();
  }
}

const char* stateName() {
  if (state == ST_WAIT) return "wait";
  if (state == ST_LOST) return "lost";
  return "run";
}

void printStatus() {
  Serial.print(F("S "));
  Serial.print(stateName());
  Serial.print(' ');
  Serial.print(rxCount);
  Serial.print(' ');
  Serial.print(badCount);
  Serial.print(' ');
  Serial.print(lostCount);
  Serial.print(' ');
  Serial.print(nAttached);
  Serial.println();
}

void updateLed(uint32_t now) {
  bool on = true;
  if (state == ST_WAIT) on = (now / 500) % 2;
  else if (state == ST_LOST) on = (now / 100) % 2;
  if (on != ledOn) {
    digitalWrite(LED_BUILTIN, on ? HIGH : LOW);
    ledOn = on;
  }
}

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  Serial.begin(BAUD);
  printLine("READY");
  lastTickMs = lastStatusMs = millis();
}

void loop() {
  uint32_t now = millis();
  while (Serial.available() > 0) feed((uint8_t)Serial.read(), now);
  if ((uint32_t)(now - lastTickMs) >= CTRL_MS) {
    lastTickMs += CTRL_MS;
    if ((uint32_t)(now - lastTickMs) >= CTRL_MS) lastTickMs = now;   // 많이 밀렸으면 몰아서 하지 않음
    tick(now);
  }
  if ((uint32_t)(now - lastStatusMs) >= 250) {
    lastStatusMs = now;
    printStatus();
  }
  updateLed(now);
}
