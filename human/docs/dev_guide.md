# 개발 안내서 (이 저장소를 이어서 고치는 사람·AI용)

무엇을 만드는지는 [README](../README.md), 팀에 보내는 형식은 [pose_json.md](pose_json.md), 남은 일은 [todo.md](todo.md).
이 문서는 **어떻게 고치고 어떻게 확인하는지**만 다룸.

## 1. 흐름과 파일

```
사진 ──> pose.py ──> people.json, people/pN.json ──> candidates.py ──> pose_candidates.json ──> preview.py ──> 확인 그림
        (인식)        (사람마다 관절·손·표정)          (후보 생성)         (배치로 보냄)            (막대 인형)
기하 결과(spatial_info.json) ─────────────────────────┘ 바닥·좌석·벽
run_human.py = 위 세 단계를 한 번에
```

| 파일 | 역할 | 주로 고치게 되는 곳 |
| --- | --- | --- |
| `pose.py` | 사람·손·얼굴 인식, 여러 명, 바닥 기준 위치 | `hand_rule()`(손동작 규칙), `detect()`(사람 탐지), 맨 위 기준값 |
| `candidates.py` | 포즈 후보 생성 | `fit_arm()`(팔 프리셋), `from_human()`, `from_presets()`, `RELATED`·`PAIR` 표, 맨 위 기준값 |
| `scene_tags.py` | 사진 내용(CLIP) + 기하 결과 → 장면 태그 | `content_tags()`, `tags_for()` |
| `preview.py` | 조합 → 막대 인형 그림 | `skeleton()` |
| `run_human.py` | 한 줄 실행, 종료 코드 | 거의 안 고침 |
| `data/presets_v060.json` | 프리셋 라이브러리(노션 스냅샷) | 손대지 않음. 원본을 받으면 통째로 교체 |
| `data/miku_body.json` | 미쿠 몸 치수 근사 + 근거 | 실제 뼈 위치를 받으면 값 교체 |
| `data/song_poses.json` | 노래 포즈 ↔ 장면 태그 표 | 태그 채우기 |
| `data/compose_rules.json` | 단독샷 부품 조합 규칙(손짓·서는 자세·분위기, 태그 가중치) | 손짓 추가, 태그 가중치 |
| `data/scene_prompts.json` | 사진 내용 태그(CLIP) 문장 표와 기준 확률 | 태그 추가, `min_prob` |
| `tools/review.py`, `tools/eval.py` | 점검 도구(전후 비교표, 모음 그림, 채점) | |
| `tools/fetch_photos.py`, `tools/make_examples.py`, `tests/test_all.py` | 사진 받기, 예시 갱신, 테스트 전부 실행 | |

코드 읽는 순서: `run_human.run()` → `pose.process()` → `candidates.generate()` → `from_human()` → `fit_arm()`.

## 2. 처음 한 번

```
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
(README의 "설치"대로 models/ 에 모델 3개)
.venv\Scripts\python tools/fetch_photos.py          # 공개 사진 32장 → photos/
.venv\Scripts\python tests/test_all.py              # 4개 전부 "통과"가 나와야 함
```

Windows 콘솔에서 한글이 깨지면 `set PYTHONUTF8=1` 후 실행.

## 3. 고치는 절차 (반드시 이 순서)

1. **증상을 사진으로 확인**: `run_human.py --photo photos\X.jpg --out out\X` → `out\X\pose_candidates_check.jpg`를 봄. 숫자만 보고 고치지 않음.
2. **고치기 전 표 저장**: `tools/review.py table > before.txt` (out/ 아래 전체의 따라하기 결과가 한 줄씩).
3. 코드 수정. 새 규칙을 더하기 전에 기존 규칙의 논리가 틀린 건 아닌지 먼저 봄(§6의 사례 참고).
4. `tests/test_all.py` 통과 확인. 규칙을 고쳤으면 그 증상을 재현하는 검사를 `tests/test_candidates.py`에 추가.
5. **고친 뒤 표와 비교**: `tools/review.py table > after.txt` 후 두 파일을 diff. 의도한 줄만 바뀌었는지, 다른 사진이 나빠지지 않았는지 확인. 바뀐 사진은 `tools/review.py sheet 모음.jpg 이름…`으로 그림을 봄.
   - `pose.py`를 고쳤으면 표를 뽑기 전에 사진들을 `run_human.py`로 다시 돌려야 함(표는 저장된 인식 결과를 씀).
6. 출력 필드가 바뀌었으면: `tools/make_examples.py` 실행 → `docs/pose_json.md`의 필드 표·변경 기록을 손으로 고침 → `tests/test_all.py`.
7. 결과를 `docs/candidate_review.md`(무엇이 왜 바뀌었는지)와 `docs/todo.md`에 반영.

## 4. 지켜야 하는 것

- **시험용 사진으로 규칙을 고치지 않음.** `docs/photo_sources.md`의 `test` 10장은 2026-11-17에 한 번 채점했음. 그 결과(틀린 사진 포함)를 보고 규칙을 고치면 그 10장은 더 이상 시험용이 아님 → 새 시험 사진을 모아야 함. 규칙 조절은 `tune` 사진과 가짜 관절 테스트로.
- **개인 사진은 저장소에 올리지 않음.** `photos/`, `out/`은 .gitignore. 예시(`examples/`)는 공개 사진 결과만. `photos/`의 일부 원본에는 GPS가 있음.
- **좌우는 항상 그 사람(또는 미쿠) 본인 기준.** 카메라를 보는 사람의 왼팔은 화면 오른쪽. 미쿠 좌표는 +X = 미쿠 왼쪽, +Y 위, +Z 앞.
- **좌표 규칙은 기하(micut-depth)와 같아야 함**: EXIF 회전 → 긴 변 1024 → `fx = f35/36 × 긴 변`. 바꾸면 관절 픽셀이 depth.npy와 안 겹침. `tests/test_pose_geo.py`가 지킴.
- **조합에 쓰는 ID는 전부 `data/presets_v060.json`에 있어야 함.** `generate()`가 `check_ids()`로 검사하므로 새 생성기도 `generate()`를 거치게 할 것.
- **기준값(임계값)은 파일 맨 위 상수로, 근거를 주석에.** 근거 없는 숫자를 본문에 넣지 않음.
- 커밋·push는 사용자가 요청할 때만.

## 5. 증상별로 볼 곳

| 증상 | 볼 곳 | 메모 |
| --- | --- | --- |
| 사람을 못 찾음 / 한 명을 놓침 | `pose.py` `find_people()`, `cover()` | MediaPipe 탐지 단계. 임계값을 낮추면 화분을 사람으로 잡았음(기각). 찾은 사람을 가리고 다시 찾음 → 원본 조각에서 재확인 |
| 같은 사람이 두 번 | `pose.py` `SAME_PERSON_IOU` | |
| 손동작이 틀림 | `pose.py` `finger_states()`, `hand_rule()` | 손을 못 찾은 것(탐지)과 찾고 틀린 것(판정)을 구분. `pose_check.jpg`의 노란 상자 = 찾음, 회색 = 못 찾음 |
| 표정이 틀림 | `pose.py` `hands_and_face()`의 `scores` | |
| 팔 프리셋이 엉뚱함 | `candidates.py` `fit_arm()` | `tools/review.py table`의 "남는 차이"가 크면 범위 한계, 작은데 다르면 선택 기준 문제 |
| 팔은 맞는데 팔꿈치·고개가 반대로 | `elbow_axis()`, `posture_of()` | 부호 가정이 틀렸을 수 있음(§7) |
| 후보 5개가 비슷비슷함 | `generate()`의 고르기, `from_presets()`의 표 | |
| 앉기·벽 후보가 안 나옴 | `load_scene()`, `bases_for()`, `preset_candidate()` | 기하 결과의 필드 이름이 바뀌었는지 확인 |
| 확인 그림이 이상함 | `preview.py` `skeleton()`, `data/miku_body.json` | 그림은 근사. 팔 프리셋 기본 모양은 `docs/arm_presets.jpg` |

## 6. 실제로 겪은 함정 (같은 실수 반복 금지)

- **조절한 뒤 남는 오차로 팔 프리셋을 고르면 안 됨.** 조절 범위가 넓은 프리셋(A10 앞으로 뻗기 등)이 뭐든 가져감. 두 번 시도해서 두 번 되돌림. 기준은 "조절 전 기본 손 위치까지의 거리".
- **MediaPipe가 잰 팔 길이를 믿지 않음.** 같은 사람도 0.26~0.56m로 흔들림. 크기 배율은 몸통 길이 기준(`miku_scale()`).
- **깊이(앞뒤)는 가장 부정확함.** 얼굴 근처 손은 실제보다 앞으로 나옴. 그래서 "관측이 프리셋보다 더 앞"인 차이만 약하게 반영.
- **귀·코 관절로 고개 기울임을 재면 항상 +12~26°로 치우침.** 얼굴 인식의 변환 행렬(`face.head_deg`)을 씀.
- **팔꿈치가 안 보인다고 팔 전체를 버리지 않음.** 손 위치는 어깨·손목으로 정해짐.
- **접촉 프리셋(볼콕 A05·턱 아래 A07·허리 A12)은 범위가 좁음.** 근처 손에 억지로 쓰면 전혀 다른 자세가 됨 → 남는 차이 3cm 이하일 때만.
- **mediapipe 1.x에는 `mp.solutions`가 없음.** `mp.tasks.vision`만. 마스크는 `.copy()` 안 하면 프로세스가 죽음.
- **손·얼굴은 원본 해상도에서 잘라야 함.** 1024로 줄인 사진에서 자르면 전신 사진의 손이 뭉개져 못 찾음.
- **사람 탐지 임계값을 낮추지 않음.** 틀린 관절보다 "사람 없음"이 나음.
- **인물 마스크는 붙어 선 옆 사람까지 번짐.** 마스크 전체로 가리면 옆 사람도 지워져서, 보이는 관절의 가로 범위 안쪽만 가림(`cover()`).
- **가린 사진에서는 바위도 사람으로 잡힘.** 관절 신뢰도로는 구분이 안 됐고(진짜 0.61~, 바위 0.50인데 몸통 관절은 둘 다 1.0), 원본 조각에서 다시 찾는 확인으로 걸러짐.
- **CLIP 태그 그룹에는 '그것이 아님' 칸이 비슷한 대상별로 있어야 함.** 물 그룹이 바다/없음뿐일 때 분수 연못·호수가 바다로 나왔음 → lake 칸을 따로 둠(`data/scene_prompts.json`).
- 파이썬 `urllib`로는 Unsplash 이미지가 401 → `tools/fetch_photos.py`는 curl을 씀.

## 7. 아직 확인 못 한 가정 (엔진이나 다른 파트 결과가 있어야 확인 가능)

| 가정 | 틀리면 생기는 일 | 확인 방법 |
| --- | --- | --- |
| `elbow` + = 바깥/위, `T07`·`N01`·`N02` + = 미쿠 왼쪽, `N03` + = 위 | 팔꿈치·고개가 반대로 움직임 | 조합 적용 엔진에서 값 하나를 넣어 보고 방향 확인. 반대면 `elbow_axis()`/`posture_of()`의 부호만 뒤집고 `preview.py`도 같이 |
| `reach` = 어깨→손 벡터를 (1+reach)배 | 팔 뻗는 정도가 다름 | 저장 조합 MV01·MV06·MV08의 "팔 길이 초과" 기록 3건과는 맞음 |
| `data/miku_body.json`의 기준점 높이 | 손 높이가 몇 cm 어긋남 | VRM 파일의 뼈 위치와 비교 |
| 사람 3D(`mp_world`)의 축이 카메라 축과 같음 | 바닥 기준 위치·방향이 틀어짐 | 사람이 찍힌 사진의 기하 결과로 `world.check.hip_depth_diff_m` 확인(한 번도 못 해 봄) |
| 기하 v5 필드 이름(`candidates.seats[].height_m`, `surfaces[].kind`) | 앉기·벽 후보가 안 나옴 | 실제 v5 결과 폴더로 `run_human.py --geo` |
| 닮음 판정(막대 인형을 눈으로) | 실제 미쿠에서는 다르게 보일 수 있음 | 렌더 결과와 비교 |
