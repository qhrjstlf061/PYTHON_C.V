"""실행기: 처음 한 번 가상환경(.venv)을 만들고 필요한 패키지를 설치한 뒤 프로그램을 실행합니다.

윈도우에서는 run_cv.bat을 더블클릭하면 이 파일이 실행됩니다.
  python launcher.py                         # 웹캠 손 조종 (sim/run_cv.py)
  python launcher.py sim/run_keyboard.py     # 다른 프로그램
  python launcher.py sim/run_cv.py --camera 1
"""
import os
import subprocess
import sys
import venv

ROOT = os.path.dirname(os.path.abspath(__file__))
VENV = os.path.join(ROOT, ".venv")
CHECK = "import mujoco, cv2, mediapipe, numpy, serial"


def venv_python():
    if os.name == "nt":
        return os.path.join(VENV, "Scripts", "python.exe")
    return os.path.join(VENV, "bin", "python")


def main():
    if sys.version_info < (3, 10):
        sys.exit(f"파이썬 3.10 이상이 필요합니다 (지금 {sys.version.split()[0]}). "
                 "https://www.python.org/downloads/ 에서 새로 설치하세요.")
    py = venv_python()
    if not os.path.exists(py):
        print("가상환경(.venv)을 만드는 중...")
        venv.create(VENV, with_pip=True)
    ready = subprocess.call([py, "-c", CHECK], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    if not ready:
        print("필요한 패키지를 설치하는 중... (처음 한 번만, 인터넷 속도에 따라 몇 분 걸려요)")
        subprocess.call([py, "-m", "pip", "install", "-q", "--upgrade", "pip"])
        req = os.path.join(ROOT, "requirements.txt")
        if subprocess.call([py, "-m", "pip", "install", "-r", req]) != 0:
            sys.exit("패키지 설치에 실패했습니다. 인터넷 연결을 확인하고 다시 실행하세요.")
        print("설치 완료\n")
    script = sys.argv[1] if len(sys.argv) > 1 else os.path.join("sim", "run_cv.py")
    sys.exit(subprocess.call([py, os.path.join(ROOT, script), *sys.argv[2:]], cwd=ROOT))


if __name__ == "__main__":
    main()
