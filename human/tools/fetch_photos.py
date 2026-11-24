"""평가·테스트용 공개 사진 받기. 사진 파일은 저장소에 없고 출처 표(docs/photo_sources.md)만 있음.

사용: .venv\\Scripts\\python tools/fetch_photos.py [--dir photos] [이름 ...]     # 이름을 안 주면 전부. 이미 있는 파일은 건너뜀
받는 것: docs/photo_sources.md의 Unsplash 사진 30장 + 예시·테스트에 쓰는 2장(mp_pose, pub_oTweoxMKdkA).
"""
import argparse, re, subprocess
from pathlib import Path

EXTRA = {"mp_pose": "https://storage.googleapis.com/mediapipe-assets/pose.jpg",       # MediaPipe 샘플 (테스트에 필요)
         "pub_oTweoxMKdkA": "https://unsplash.com/photos/oTweoxMKdkA/download?force=true&w=2400"}


def sources():
    table = Path(__file__).resolve().parent.parent.joinpath("docs", "photo_sources.md").read_text(encoding="utf-8")
    urls = {f"pub_{i}": f"https://unsplash.com/photos/{i}/download?force=true&w=2400"
            for i in re.findall(r"^\| pub_(\S+)\.jpg \|", table, re.M)}
    return {**urls, **EXTRA}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*")
    ap.add_argument("--dir", default="photos")
    a = ap.parse_args()
    out = Path(a.dir)
    out.mkdir(exist_ok=True)
    src = sources()
    for name in a.names or src:
        path = out / f"{name}.jpg"
        if path.exists():
            continue
        # curl로 받음(Windows 10 이상 기본 포함). 파이썬 urllib로는 Unsplash 이미지 서버가 401을 돌려줌(실측)
        data = subprocess.run(["curl", "-sL", "--max-time", "120", src[name]], capture_output=True).stdout
        if data[:2] != b"\xff\xd8":
            print(f"실패(JPEG 아님): {name}")
            continue
        path.write_bytes(data)
        print(f"받음: {path} ({len(data) // 1024} KB)")


if __name__ == "__main__":
    main()
