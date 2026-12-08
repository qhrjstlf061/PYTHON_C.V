// 자동으로 만든 파일입니다. 직접 고치지 마세요.
// common/config.py를 고친 뒤  python firmware/export_config.py  를 실행하면 다시 만들어집니다.
#pragma once

#define FW_NAME "robot_arm"
#define FW_VERSION 1
#define CONFIG_ID "4351"

const uint8_t N_JOINTS = 6;
// "base_yaw", "shoulder", "elbow", "wrist_pitch", "wrist_roll", "gripper"
const uint8_t PINS[N_JOINTS] = {3, 5, 6, 9, 10, 11};
// 관절별 허용 펄스 범위 (us). 이 밖의 값은 잘라서 씀
const int US_LO[N_JOINTS] = {500, 500, 501, 861, 500, 1100};
const int US_HI[N_JOINTS] = {2500, 2500, 2500, 2138, 2500, 1900};
const int US_MIN = 500, US_MAX = 2500;   // 이 밖의 값이 오면 묶음 전체를 버림

// 동작 다듬기 (common/motion.py 와 같은 계산)
const uint16_t CTRL_MS = 20;
const float CTRL_DT = 0.020f;
const float MAX_VEL_US = 2200.0f;
const float MAX_ACC_US = 16000.0f;
const float SNAP_US = 1.000f;

// 안전
const uint16_t LINK_TIMEOUT_MS = 500;   // 신호가 끊기면 그 자세 그대로 멈춤
const uint16_t ATTACH_GAP_MS = 300;    // 서보를 하나씩 켜는 간격
const long BAUD = 115200;
