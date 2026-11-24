"""테스트 전부 실행. 사용: .venv\\Scripts\\python tests/test_all.py
photos/mp_pose.jpg가 필요한 테스트가 있음(tools/fetch_photos.py로 받음). 하나라도 실패하면 종료 코드 1.
"""
import subprocess, sys, time
from pathlib import Path

TESTS = ["test_candidates.py", "test_people.py", "test_run.py", "test_pose_geo.py"]
failed = []
for t in TESTS:
    if t == "test_pose_geo.py" and not Path("ref/MICUT--placement-decision-data").exists():
        print(f"건너뜀 {t:22s}        기하 결과 폴더(ref/MICUT--placement-decision-data)가 없음")
        continue
    t0 = time.perf_counter()
    r = subprocess.run([sys.executable, "-X", "utf8", str(Path(__file__).parent / t)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    last = (r.stdout.strip().splitlines() or [""])[-1]
    print(f"{'통과' if r.returncode == 0 else '실패'}  {t:22s} {time.perf_counter() - t0:5.1f}s  {last[:110]}")
    if r.returncode:
        failed.append(t)
        print("   " + "\n   ".join(r.stderr.strip().splitlines()[-6:]))
print("전부 통과" if not failed else f"실패: {failed}")
sys.exit(1 if failed else 0)
