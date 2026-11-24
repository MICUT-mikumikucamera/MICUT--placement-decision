# combo → pose_ref 변환기

포즈 후보의 **조합(combo, 파츠 ID 목록)** 을 IK/렌더가 바로 쓰는 **최종 뼈 회전값 파일**로 바꿉니다. 결과 파일 하나는 `baked/poses.json`의 한 항목과 같은 형식이고, IK(`MICUT-ik` `feat/vrm-render`)가 `placement.json`의 `pose_ref`로 읽습니다.

왜 필요한가: 등록 포즈(`COL_*`, `MV*`, `EX01`)는 미리 구워 둔 `baked/poses.json`이 있지만, 사람 따라하기나 단독샷 부품 조합은 사진마다 새로 만들어집니다. 조합 → 뼈 회전 계산(팔 IK, 양손 세트, 손가락, 팔토시 보정, 얼굴 접촉)은 프리셋 작업창 엔진에만 있어서, 그 엔진을 그대로 돌리는 도구입니다.

## 준비 (한 번)

- Node.js 22 이상, Chrome(없으면 `npx playwright install chromium`)
- 미쿠 모델 `miku.vrm` (SHA256이 `manifest.json`의 `modelSha256`과 같아야 함. 저장소에는 없음)

```powershell
cd tools/combo-to-pose
npm install
```

## 사용

```powershell
# 포즈 후보 파일 통째로: 등록 포즈(combo_ref 있음)는 건너뛰고 나머지를 굽는다
node tools/combo-to-pose/combo_to_pose.mjs --candidates <결과폴더>/pose_candidates.json --model <miku.vrm>
#  → <결과폴더>/poses_runtime/c0.json, c1.json … + index.json(목록·상태)

# 조합 하나만
node tools/combo-to-pose/combo_to_pose.mjs --combo combos/COL_V.json --out out.json --model <miku.vrm>
```

| 옵션 | 뜻 |
|---|---|
| `--model` | 미쿠 VRM 경로. 없으면 환경변수 `MICUT_VRM` |
| `--out-dir` | `--candidates`일 때 저장 폴더. 기본은 `pose_candidates.json` 옆 `poses_runtime/` |
| `--all` | 등록 포즈 후보도 같이 굽기 |
| `--preview 1` | 정면 미리보기 `c0.png`도 저장(`previews/`와 같은 카메라) |
| `--chrome` | Chrome 실행 파일. 없으면 `CHROME_PATH` → 로컬 Chrome → Playwright Chromium |

종료 코드: 0 = 전부 성공, 1 = 입력·설정 오류, 2 = 일부 조합 실패(`index.json`에 이유).

처리 시간: 브라우저와 모델을 읽는 데 약 5초, 그다음 조합당 1초 미만(28개 약 16초, 노트북 CPU).

## 결과 쓰는 법

- **포즈(후보 생성):** 굽고 나서 후보에 `"pose_ref": "poses_runtime/c0.json"`처럼 경로를 붙입니다. `index.json`의 `ik_supported`가 `false`인 후보(쪼그리기·바닥 앉기 `B08`~`B12`)는 지금 IK가 받지 않습니다. `status`·`notices`는 엔진의 자동 보정·경고 내용입니다(예: "문제 있음"이면 겹침 경고가 있음).
- **배치:** 후보에 `pose_ref`가 있으면 `placement.json`에 `pose_id`(새 ID, 예 `gen_c0`)와 `pose_ref`를 그대로 넣습니다. IK 규칙상 `pose_ref` 경로는 `placement.json`이 있는 폴더 기준 상대 경로여야 하므로, 파일이 그 폴더 안에 있어야 합니다.
- **IK:** 추가 작업 없음. 등록 포즈와 같은 변환기(`web/preset_pose.js`)로 읽습니다.

## 엔진과 데이터

- `engine/`은 PM 로컬 작업창 v0.6.0 런타임의 복사본입니다. 파일별 SHA256은 `engine/SOURCES.json`에 있고, `in_baked_export: true`는 `baked/verification.json`에 기록된 파일(= `baked/poses.json`을 만든 엔진)과 같다는 뜻입니다.
- 파츠 라이브러리는 이 저장소의 `library/library.json`, 조합 목록은 `combos/`를 읽습니다. 그래서 같은 버전의 등록 포즈와 결과가 일치합니다.
- 검증(2026-11-19): `combos/` 28개를 이 도구로 다시 구워 `baked/poses.json`과 비교 → 뼈 회전·정규화 포즈·루트 변환·모프·상태 메시지 전부 차이 0. Pose repo(main `dc5824c`)의 단독샷 조합 후보 4개와 사람 따라하기 후보 1개를 구워 IK repo(`feat/vrm-render` `d0dad5d`)의 `pose_ref` 로더에 넣어 모두 통과.
- 작업창 엔진이 바뀌면 `engine/`을 다시 복사하고 `SOURCES.json`, baked 포즈를 같이 갱신합니다.
