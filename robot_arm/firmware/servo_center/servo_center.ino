/*
  서보 초기화(가운데 맞추기) + 수동 테스트 스케치

  1) 업로드하면 서보 6개가 모두 1500us(가운데)로 갑니다.
  2) 그 상태에서 서보 혼을 끼웁니다. 혼을 끼우는 자세는 README "서보 초기화" 참고.
  3) 조립 후에는 시리얼 모니터(115200, 줄 끝: 새 줄)로 하나씩 움직여 보며
     회전 방향과 어긋남을 확인합니다.

  명령 (한 줄씩 입력)
    3 5 6 9 10 11 : 쉴드에 인쇄된 핀 번호로 서보 선택
                    (3 베이스, 5 어깨, 6 팔꿈치, 9 손목 상하, 10 손목 회전, 11 그리퍼)
    + / -   : 선택한 서보 +10 / -10 us
    > / <   : 선택한 서보 +100 / -100 us
    1650    : 선택한 서보를 1650us로 (500~2500)
    c       : 모두 1500us로
    x       : 모두 힘 빼기 (손으로 돌릴 수 있음, 다시 움직이면 자동으로 힘 들어감)
    p       : 현재 값 출력

  서보는 한 번에 확 돌지 않고 초당 400us(약 36도) 속도로 천천히 움직입니다.
  (혼을 끼운 뒤 잘못된 값을 넣어도 팔이 세게 부딪히지 않게)

  배선: 센서 쉴드 V5.0, 서보는 쉴드 숫자 3 5 6 9 10 11 칸에 꽂음
        (주황/노랑 선이 S 쪽, 갈색 선이 G 쪽. 0, 1번은 USB 통신용이라 쓰면 안 됨)
  서보 전원은 SMPS(5V) -> 쉴드 파란 단자대로 (README "배선 (전원)"). USB 전원으로는 서보 6개를 못 돌립니다.
*/
#include <Servo.h>

const uint8_t N = 6;
const uint8_t PINS[N] = {3, 5, 6, 9, 10, 11};
const char* NAMES[N] = {"base", "shoulder", "elbow", "wrist_pitch", "wrist_roll", "gripper"};

const int US_MIN = 500, US_MAX = 2500, US_CENTER = 1500;
const float SPEED_US_PER_S = 400.0;
const uint16_t TICK_MS = 20;

Servo servo[N];
float cur[N];
int target[N];
bool attached[N];
uint8_t sel = 0;

void attachOne(uint8_t i) {
  if (attached[i]) return;
  servo[i].writeMicroseconds((int)cur[i]);  // attach 직후 엉뚱한 위치로 튀지 않게 먼저 값 설정
  servo[i].attach(PINS[i], US_MIN, US_MAX);
  attached[i] = true;
}

void setTarget(uint8_t i, int us) {
  target[i] = constrain(us, US_MIN, US_MAX);
  attachOne(i);
}

void printAll() {
  for (uint8_t i = 0; i < N; i++) {
    Serial.print(i == sel ? "> D" : "  D");
    Serial.print(PINS[i]);
    Serial.print(' ');
    Serial.print(NAMES[i]);
    Serial.print(": ");
    if (attached[i]) {
      Serial.print(target[i]);
      Serial.println(" us");
    } else {
      Serial.println("off");
    }
  }
}

void handle(String s) {
  s.trim();
  if (s.length() == 0) return;
  char c = s.charAt(0);
  if (s == "+") {
    setTarget(sel, target[sel] + 10);
  } else if (s == "-") {
    setTarget(sel, target[sel] - 10);
  } else if (s == ">") {
    setTarget(sel, target[sel] + 100);
  } else if (s == "<") {
    setTarget(sel, target[sel] - 100);
  } else if (s == "c") {
    for (uint8_t i = 0; i < N; i++) setTarget(i, US_CENTER);
  } else if (s == "x") {
    for (uint8_t i = 0; i < N; i++) {
      servo[i].detach();
      attached[i] = false;
    }
  } else if (s == "p") {
    // 출력만
  } else if (isDigit(c)) {
    long v = s.toInt();
    if (v >= US_MIN && v <= US_MAX) {
      setTarget(sel, (int)v);           // 500 이상: 펄스 값
    } else {
      int8_t found = -1;                // 500 미만: 쉴드 핀 번호로 선택
      for (uint8_t i = 0; i < N; i++) {
        if (PINS[i] == v) found = i;
      }
      if (found < 0) {
        Serial.println("핀 번호 3 5 6 9 10 11 또는 펄스 500~2500 을 넣으세요");
        return;
      }
      sel = found;
    }
  } else {
    Serial.println("명령: 핀 번호(3 5 6 9 10 11), + - > <, 500~2500, c, x, p");
    return;
  }
  printAll();
}

void setup() {
  Serial.begin(115200);
  for (uint8_t i = 0; i < N; i++) {
    cur[i] = US_CENTER;
    target[i] = US_CENTER;
    attached[i] = false;
    attachOne(i);
    delay(200);  // 서보가 한꺼번에 움직이면 순간 전류가 커서 하나씩 켬
  }
  Serial.println("모든 서보 1500us (가운데). 이 상태에서 혼을 끼우세요.");
  printAll();
}

void loop() {
  static String line;
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n' || ch == '\r') {
      handle(line);
      line = "";
    } else if (line.length() < 16) {
      line += ch;
    }
  }

  static unsigned long last = 0;
  unsigned long now = millis();
  if (now - last < TICK_MS) return;
  last = now;
  const float step = SPEED_US_PER_S * TICK_MS / 1000.0;
  for (uint8_t i = 0; i < N; i++) {
    if (!attached[i]) continue;
    float d = target[i] - cur[i];
    if (fabs(d) <= step) cur[i] = target[i];
    else cur[i] += (d > 0 ? step : -step);
    servo[i].writeMicroseconds((int)cur[i]);
  }
}
