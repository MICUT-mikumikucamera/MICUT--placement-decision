# MICUT-human — 사람 인식·포즈 후보

사진 한 장에서 두 가지를 만듭니다.

1. **사람 인식** (`pose.py`): 사진 속 사람 전원의 관절 33개, 발 위치·화면상 키, 손동작, 표정, 인물 목록. 석훈님 기하 결과(`micut-depth`)가 있으면 바닥 기준 사용자 위치도 계산합니다.
2. **미쿠 포즈 후보** (`candidates.py`): 사람 관측과 장면에 맞는 미쿠 포즈 후보 최대 5개. 임성진님 프리셋 라이브러리 v0.6.0의 조합 형식(`micut-pose-combo/0.6`)으로 내보냅니다. 위치는 넣지 않습니다(배치 담당).

팀에 보내는 JSON 형식 설명은 [docs/pose_json.md](docs/pose_json.md), 남은 일은 [docs/todo.md](docs/todo.md), 코드를 이어서 고치는 방법은 [docs/dev_guide.md](docs/dev_guide.md)에 있습니다.

- 좌표 규칙은 `micut-depth/pipeline.py`와 같습니다. 같은 사진이면 관절 픽셀이 `depth.npy`와 그대로 겹칩니다.
  - EXIF 회전 적용 → 긴 변 1024px로 축소
  - `fx = 35mm 환산 초점거리 / 36 × 긴 변`
- 사용자 위치는 미쿠 배치 manifest와 같은 형식(`anchor_type: feet_center_on_ground`, `anchor_position`, `facing_direction`)으로 나옵니다.

## 설치

Python 3.12 기준 (Windows)

```
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

MediaPipe 모델 3개를 `models/`에 받습니다.

```
mkdir models
curl -L -o models/pose_landmarker_heavy.task https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_heavy/float16/latest/pose_landmarker_heavy.task
curl -L -o models/gesture_recognizer.task https://storage.googleapis.com/mediapipe-models/gesture_recognizer/gesture_recognizer/float16/latest/gesture_recognizer.task
curl -L -o models/face_landmarker.task https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task
```

## 실행

```
.venv\Scripts\python run_human.py --photo 사진.jpg --out out\사진 [--geo <기하 결과 폴더>]   # 한 번에: 인식 → 후보 → 확인 그림
.venv\Scripts\python run_human.py --stage people --photo 사진.jpg --out out\사진                  # 앱 흐름 1단계: 인식만
.venv\Scripts\python run_human.py --stage candidates --out out\사진 --person p0   (또는 --solo)   # 2단계: 고른 인물로 후보만
```

앱에서 따라 할 사람을 고르는 흐름에서는 두 단계로 나눠 부릅니다(`recommended_person_id`가 `null`이면 선택 없이 `--solo`).

종료 코드: 0 = 후보 있음(사람이 없어도 단독샷 후보로 0), 2 = 후보 없음(`NO_SUPPORT`), 1 = 그 밖의 오류. 자세한 표는 [docs/pose_json.md](docs/pose_json.md)의 "실행 방법과 종료 코드".

단계별로 따로 돌릴 수도 있습니다.

```
.venv\Scripts\python pose.py 사진.jpg                        # 1) 사람 인식
.venv\Scripts\python pose.py --geo <기하 결과 폴더>           #    + 바닥 기준 위치 (폴더의 image.jpg, spatial_info.json, depth.npy 사용)
.venv\Scripts\python candidates.py out\사진                  # 2) 포즈 후보 (장면 정보가 없으면 바닥 서기 가정)
.venv\Scripts\python candidates.py out\사진 --geo <기하 결과 폴더>   # 좌석 높이에 맞는 앉기 후보 추가
```

`candidates.py` 옵션

| 옵션 | 뜻 |
| --- | --- |
| `--person p1` | 참고 인물 지정. 기본은 `people.json`의 추천 인물 |
| `--solo` | 사람을 따라 하지 않고 저장 조합만 |
| `--mirror` | 거울처럼 좌우 반전(사람 오른팔 → 미쿠 왼팔). 기본은 같은 쪽 |
| `--tags sea,night` | 장면 태그 수동 지정. 태그에 맞는 노래 포즈 후보가 추가됨(자동 태그는 아직 없음) |
| `--job-id` | BE 작업 ID를 결과에 기록(`pose.py`도 같은 옵션) |

결과는 `out/<사진이름>/`에 생깁니다.

| 파일 | 내용 |
| --- | --- |
| `people.json` | 인물 목록: 사람마다 화면 범위, 크기, 따라하기 가능 여부, 추천 인물 |
| `people/p0.json` … | 인물별 상세(아래 `user` 블록과 같은 형식) |
| `people_mask.png` | 픽셀값 = 인물 번호 + 1 (p0 = 1), 0 = 사람 아님 |
| `pose_info.json`, `person_mask.png` | 추천 인물 1명의 결과(여러 명 지원 전 형식 그대로) |
| `pose_candidates.json` | 미쿠 포즈 후보 |
| `pose_candidates_check.jpg` | 확인용: 사진 옆에 후보별 막대 인형(왼쪽 정면, 오른쪽 옆모습. 주황 = 미쿠 왼팔). `preview.py out\사진`으로도 생성. 팔 프리셋 13종 기본 위치는 [docs/arm_presets.jpg](docs/arm_presets.jpg) |
| `pose_check.jpg` | 확인용: 관절 점(초록 = 보임, 빨강 = 신뢰도 낮음), 손·얼굴 인식 영역과 결과. 분홍 = 추천 인물, 파랑 = 나머지 |

종료 코드: 사람이 없으면 `pose.py`가 1(`people.json`의 `status: "no_person"`, `pose_info.json`의 `error: "no_person"`). 후보가 하나도 없으면 `candidates.py`가 1(`failure.code: "NO_SUPPORT"`).

### 예시

| 폴더 | 사진 | 보여주는 것 |
| --- | --- | --- |
| `examples/mp_pose/` | MediaPipe 공식 예제 (전신 요가 자세) | 관절 33개, 발 위치, `feet_ok`, `body_height_px`. 양팔 벌린 자세 → 팔 프리셋 A11(옆으로 벌리기) |
| `examples/unsplash_v/` | [Unsplash 사진](https://unsplash.com/photos/oTweoxMKdkA) (Brooke Cagle, Unsplash License) | 손동작 `Victory`, 표정 `happy` → 팔 A03(얼굴 옆) + 손가락 H05(브이) + 표정 E01(미소). 반대손 V는 화면 끝에 잘려 건너뜀 |
| `examples/people.example.json` | (설명용 값) | 두 명 중 한 명이 작아서 대상에서 빠지는 경우 |
| `examples/pose_candidates.example.json` | unsplash_v 관측 + 가상의 좌석 1개 | 서기·앉기 따라하기 후보와 저장 조합 후보 |

![전신 예시](examples/mp_pose/pose_check.jpg)
![손동작·표정 예시](examples/unsplash_v/pose_check.jpg)

직접 재현하려면 아래처럼 실행합니다.

```
mkdir photos
curl -L -o photos/mp_pose.jpg https://storage.googleapis.com/mediapipe-assets/pose.jpg
curl -L -o photos/pub_oTweoxMKdkA.jpg "https://unsplash.com/photos/oTweoxMKdkA/download?force=true"
.venv\Scripts\python pose.py photos/pub_oTweoxMKdkA.jpg
.venv\Scripts\python candidates.py out/pub_oTweoxMKdkA
```

## 포즈 후보가 만들어지는 방식

후보는 출처별 함수가 각자 만들고(`candidates.py`의 `GENERATORS`), 최대 5개를 남깁니다. 종류마다 최고 1개를 먼저 넣고 남는 자리를 점수순으로 채워서, 따라하기 변형만으로 다 차지 않습니다.

| 출처(`source`) | 내용 | 상태 |
| --- | --- | --- |
| `human` | 사람의 팔·손동작·표정을 미쿠 프리셋으로 옮김. 하체는 장면으로 정함(바닥 → 서기 B01, 좌석 높이 0.38~0.52m → 앉기 B05, 0.62~0.82m → 높은 좌석 B07) | 구현 |
| `preset` | 저장 조합(브이, 손 인사, 하트 등). 관측한 손동작과 같은 조합(`relation: same`), 짝이 되는 다른 조합(`pair`), 기본 목록 순 | 구현(짝 표는 임시) |
| `song` | 장면 태그와 맞는 노래 상징 포즈(`data/song_poses.json`) | 태그 표는 15곡 중 3곡만. 장면 태그는 사진 내용(CLIP: indoor/outdoor·night·sea·sky·stage)과 기하 결과(seat·wall)에서 자동 |
| `scene` | 단독샷 부품 조합: 손짓(손 인사·허리 손 브이·양팔 벌리기·하늘 가리키기 등 9종) × 서는 자세(B01~B03, 좌석이 있으면 앉기) × 표정·고개. 장면 태그와 맞는 손짓이 앞으로 옴(`data/compose_rules.json`) | 구현(사람이 없을 때만). 규칙 값은 임시, 실제 미쿠로 확인 전 |

사람 팔 → 팔 프리셋 변환

- 손목 위치를 미쿠 몸 기준 [바깥, 위, 앞]으로 바꾼 뒤, 기본 손 위치가 가장 가까운 팔 프리셋(A01~A13)을 고르고 남는 차이를 `up`·`side`·`fwd`·`reach`로 채웁니다. 허용 범위를 넘는 만큼은 `fidelity.*_arm_residual_m`에 남습니다.
- 크기 변환: 미쿠 팔 길이 0.398m(저장 조합의 "팔 길이 초과" 기록에서 역산) ÷ 사람 팔 길이.
- 어깨나 손목이 가려지면(visibility 0.5 미만) 그 팔은 A01(편하게 내리기)로 둡니다.
- 팔꿈치 방향(`elbow`), 몸통 옆 기울임(`T07`), 고개(`N01`~`N03`)도 옮깁니다. 부호(+가 어느 쪽인지)는 라이브러리 설명으로 가정한 것이라 엔진에서 확인이 필요합니다.
- 몸 치수 근사값은 `data/miku_body.json`에 값마다 근거와 함께 있습니다.
- 미쿠 뼈 위치를 모르는 상태라 머리·가슴 기준점은 근사입니다. **어떤 프리셋이 골라지는지는 사진과 대조했지만 cm 단위 값은 참고용**이고, 실제 미쿠에 적용한 모습은 아직 확인하지 못했습니다(조합 적용 엔진 필요).

## pose_info.json / people/pN.json

`image`, `camera` 블록은 `spatial_info.json`과 같은 형식입니다. EXIF에 초점거리가 없으면 24mm로 가정하고 `camera.assumed: true`로 표시합니다.

`user` 블록(`people/pN.json`은 이 블록에 `person_id`, `mask_value`가 붙은 것):

| 필드 | 내용 |
| --- | --- |
| `joints[33]` | `id`, `name`(MediaPipe 관절 이름), `px`(1024 기준 픽셀 [u, v]), `visibility`(0~1), `presence`, `mp_world` |
| `joints[].mp_world` | MediaPipe 3D 원본. 미터 단위, 원점 = 양 엉덩이 중앙, x 오른쪽·y 아래·z 카메라에서 멀어짐 |
| `feet` | 좌·우 뒤꿈치/발끝 px, `min_visibility`, `feet_ok`(발 관절이 모두 잘 보이는지, false면 재촬영 안내 대상) |
| `body_height_px` | 화면상 키 = 사람 마스크 맨 윗줄 ~ 가장 낮은 발 관절. 발이 잘리면 `null` |
| `world` | `--geo`일 때만. `anchor_position`(발 위치를 바닥 평면에 투영한 점의 중점), `facing_direction`, `joints_world`(관절 33개 월드 좌표), `check.hip_depth_diff_m`(엉덩이 깊이 비교, 검증용) |
| `hands.left/right` | `gesture`(`Victory`/`Open_Palm`/`Closed_Fist`/`null`), `raised`(손목이 어깨보다 위), `fingers`(손가락별 펴짐 + `tip_gap_ratio`: 검지·중지 끝 간격 ÷ 뿌리 간격), `mp_gesture`(MediaPipe 기본 분류기 결과, 참고용) |
| `hands.two_hand_heart` | 양손 하트 여부 |
| `face` | `preset`(VRM 1.0 표정 이름: `happy`/`surprised`/`angry`/`sad`/`neutral`), `scores`, `blendshapes`(MediaPipe 표정 수치 52개 원본) |

좌/우(`left_*`, `hands.left`)는 **사람 본인 기준**입니다. 정면 사진에서 `left_*`는 화면 오른쪽에 있습니다.

## 동작 방식 (인식)

- 손·얼굴은 관절 위치로 영역을 정한 뒤 **원본 해상도 사진에서 잘라 확대**해서 인식합니다. 전신 사진은 손이 10~20px라 사진 전체로는 인식되지 않습니다.
- 손동작 판정은 손가락 관절 21개 위치를 보는 **직접 만든 규칙**입니다. 예: Victory = 검지·중지 펴짐 + 약지·새끼 접힘 + 두 손가락이 벌어짐(`tip_gap_ratio` 1.2 이상, 붙인 두 손가락은 V로 안 봄). MediaPipe 기본 분류기는 같은 V도 자르는 위치에 따라 결과가 바뀌어서 `mp_gesture`에 참고용으로만 남겼습니다.
- 여러 명이면 화면에서 큰 사람부터 `p0`, `p1` … 입니다. 사람 높이가 사진 높이의 15% 미만이거나 팔 관절이 절반 넘게 가려진 사람은 따라하기 대상에서 뺍니다(`eligible: false`).
- 판정 기준값(손가락 각도 37도, V 벌림 1.2배, 하트 거리 손바닥 0.6배, 표정 0.3, 사람 크기 15%)은 임시값입니다. 사진을 더 모아 조정할 예정입니다.

## 테스트와 개발 도구

```
.venv\Scripts\python tools/fetch_photos.py        # 테스트·평가용 공개 사진 32장을 photos/로 (출처: docs/photo_sources.md)
.venv\Scripts\python tests/test_all.py            # 테스트 전부
```

| 테스트 | 확인하는 것 |
| --- | --- |
| `tests/test_candidates.py` | 팔 프리셋·팔꿈치·고개·몸통 복원(가짜 관절), 손동작·표정 대응, 장면별 후보, 출력 구조, 확인 그림 |
| `tests/test_people.py` | 여러 명: 합성한 2인 사진, 마스크 번호, 사람 없음 |
| `tests/test_run.py` | 한 줄 실행의 종료 코드, 출력 파일, 연속 처리 시간 |
| `tests/test_pose_geo.py [기하 결과 폴더]` | 바닥 기준 위치 계산. sample1 바닥 점 2000개를 depth.npy 결과와 비교해 차이 중앙값 1.3cm (`MICUT--placement-decision` 저장소의 data 폴더 필요, 없으면 `tests/test_all.py`가 건너뜀) |

| 도구 | 쓰임 |
| --- | --- |
| `tools/review.py table` / `sheet` | 규칙을 고치기 전후 결과 비교표, 사진과 후보를 나란히 놓은 모음 그림 |
| `tools/eval.py data/labels.public.csv` | 라벨과 비교해 탐지율·판정 정확도 |
| `tools/make_examples.py` | 출력 형식이 바뀌었을 때 `examples/`와 문서의 JSON 블록을 실제 출력으로 갱신 |

코드를 고치는 절차와 주의할 점은 [docs/dev_guide.md](docs/dev_guide.md)에 있습니다.

## 확인된 수준

공개 사진 30장을 조절용 20 / 시험용 10으로 나눠, 시험용은 규칙을 다 고친 뒤 한 번만 채점했습니다(2026-11-17). 사진 수가 적어 대략적인 수준입니다. 자세한 표는 [docs/candidate_review.md](docs/candidate_review.md).

| 항목 | 시험용 10장 결과 |
| --- | --- |
| 따라하기 후보의 팔이 사진과 닮음(확인 그림으로 눈 판정) | 16개 중 13개 |
| 사람 탐지 | 사람 있는 사진 7/7, 사람 수 일치 8/9, 사람 없는 사진 오탐 0/2 |
| 손동작(찾은 손 중) | 3/5 |
| 표정(찾은 얼굴 중) | 5/5 |

## 처리 시간

노트북 CPU 실측(2026-11-19): `run_human.py` 첫 실행 약 10초(MediaPipe·CLIP 모델 읽기 포함), 같은 프로세스에서 이어서 처리하면 장당 약 0.5~0.8초(포즈 0.3초 + 손·얼굴 인당 0.25초 + 사진 내용 태그 0.1초 + 그림 저장). 사람이 있으면 가리고 다시 찾는 단계가 0.05~0.5초 더 듭니다. 서버에서는 `run_human.detect_people()`·`make_candidates()`를 함수로 불러 모델을 한 번만 읽습니다.

## 한계

- **포즈 후보를 실제 미쿠에 적용해 본 적이 없습니다.** 조합을 관절 회전으로 바꾸는 엔진이 이 저장소에 없어서, 지금은 ID·범위·구조 검사와 사진 대조까지만 했습니다.
- **프리셋 라이브러리는 노션 스냅샷을 옮긴 것**(`data/presets_v060.json`)입니다. 원본 파일을 받으면 교체합니다.
- **바닥 기준 위치는 계산식 검증까지만 했습니다.** 사람이 찍힌 사진의 기하 결과가 아직 없습니다.
- **사람이 화면에 작게 찍히거나 가려지면 사람을 찾지 못합니다.** 여러 명일 때도 작은 사람(뒤 배경 행인 등)은 대부분 목록에 안 나옵니다. 손이 작으면 손동작도 인식되지 않습니다.
- **나란히 서거나 붙어 선 사람**은 한 번에 다 잡히지 않아서, 찾은 사람을 가리고 다시 찾습니다(2026-11-17 추가). 가린 사진에서 새로 나온 사람은 원본에서 그 자리만 잘라 다시 찾았을 때도 나와야 받습니다. 조절용 사진 2장(3명·2명)에서 전원이 나오고, 조절용 43장에서 잘못 추가된 사람은 없었습니다. 새 사진으로 채점한 적은 아직 없습니다. 붙어 선 사람은 서로의 인물 영역(마스크)이 겹칩니다. 같은 사람이 두 번 잡히는 경우는 걸러냅니다.
- **사진 내용 태그(CLIP)는 조절용 사진 31장을 눈으로 본 수준입니다.** 실내/실외는 대부분 맞고, 넓은 호수는 바다(`sea`)로 나옵니다(2장). 밤·무대 사진은 조절용에 없어 확인하지 못했습니다. 기준값은 `data/scene_prompts.json`.
- **단독샷 부품 조합 규칙(`data/compose_rules.json`)은 사람이 판단해 넣은 임시값**이고, 실제 미쿠로 확인하지 않았습니다. 확인 그림은 다리 자세(B02·B03)를 구분해 그리지 못합니다.
- 손동작이 없는 손(물건 든 손, 맞잡은 손)을 브이·주먹·손바닥으로 잘못 보는 경우가 있습니다(공개 사진 27장 중 4건).
- 팔 깊이(앞뒤)는 MediaPipe 추정이 부정확해서 프리셋을 고를 때 조금만 반영합니다. 몸 뒤로 뺀 팔(A02)은 따라하지 않습니다.
- 손을 특이한 각도로 들면(예: 엄지를 옆으로 뻗은 V) 손가락 위치 자체가 틀리게 잡혀 판정에 실패합니다.
- 주먹(`Closed_Fist`)은 엄지까지 접혀 있다고 판정될 때만 나옵니다. 주먹 쥔 엄지가 펴진 것으로 잡히는 경우가 많아 놓치기 쉽습니다.
- 뒷모습 사진도 관절은 나오지만, 얼굴 점이 뒤통수에 찍히고 좌/우·정면 방향이 맞는지는 확인하지 않았습니다.
