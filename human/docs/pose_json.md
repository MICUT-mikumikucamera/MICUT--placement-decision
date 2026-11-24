# 포즈·사람 인식 · 보내는 JSON

## 담당·전달 범위

- 담당: 신소연
- 보내는 JSON 2개
  1. **인물 목록** (`people.json`) → 앱(프론트)의 참고 인물 선택 화면. PM을 통해 전달.
  2. **포즈 후보** (`pose_candidates.json`) → 배치(정성윤님).
- 포즈 후보는 사람이 있든 없든 만듦. **최종 장면 위치는 넣지 않음**(배치 담당).
- 포즈 표현은 임성진님 프리셋 라이브러리 **v0.6.0**(`micut-pose-combo/0.6` 조합 형식)을 그대로 씀. 사람 따라하기 후보도 같은 조합 형식으로 표현해서, 배치·IK는 후보 출처와 관계없이 한 형식만 받음.
- 일정: JSON 초안 11/16 공유, 같은 날 1차 구현(`MICUT-human` 저장소의 `pose.py`, `candidates.py`).

## 작성 상태

**구현됨 (2026-11-19 기준)** · 필드명은 배치·IK 확인 후 확정. 아래 JSON은 실제 코드 출력과 같은 형식(①은 설명용 값, ②는 공개 사진 실제 출력).

구현 범위: 여러 명 인식·인물 목록, 두 단계 실행(인식 → 앱에서 인물 선택 → 후보), 사람 따라하기 후보, 저장 조합·노래 포즈 후보, 단독샷 부품 조합, 사진 내용 태그(CLIP), 장면(바닥·좌석·벽)에 따른 서기·앉기. **아직 안 된 것**: 후보를 실제 미쿠에 적용한 모습 확인(조합 적용 엔진 필요), 배치·IK와 실제 연결.

## 보내는 JSON ① 인물 목록 (`people.json`)

```json
{
  "schema_version": "micut.people/0.1",
  "job_id": "j_20261119_a1b2c3d4e5f6",
  "image": {"width": 3000, "height": 4000},
  "status": "ok",
  "people": [
    {
      "person_id": "p0",
      "bbox_norm": [0.31, 0.18, 0.62, 0.93],
      "height_ratio": 0.75,
      "confidence": 0.98,
      "eligible": true,
      "reason": null,
      "gesture_preview": {"left": "Victory", "right": null, "two_hand_heart": false},
      "pose_ref": "people/p0.json"
    },
    {
      "person_id": "p1",
      "bbox_norm": [0.78, 0.40, 0.84, 0.52],
      "height_ratio": 0.12,
      "confidence": 0.71,
      "eligible": false,
      "reason": "too_small",
      "gesture_preview": null,
      "pose_ref": "people/p1.json"
    }
  ],
  "recommended_person_id": "p0",
  "policy": {"min_height_ratio": 0.15, "min_joint_visibility": 0.5}
}
```

앱이 돌려주는 선택 결과(백엔드 연결 형식 11/18: `POST /api/v1/jobs/{job_id}/person`):

```json
{"mode": "human", "person_id": "p0"}
```

따라하기를 안 하면 `{"mode": "solo", "person_id": null}`. AI에는 `--person p0` 또는 `--solo`로 넘어옴.

### 필드·값 설명 ①

| 필드 | 값 예시·자료형 | 의미·단위·좌표 기준 | 누락 시 처리 |
| --- | --- | --- | --- |
| schema_version | "micut.people/0.1" | 형식 버전 | 필수 |
| job_id | string / null | BE 작업 ID 그대로(`--job-id`). 안 넘기면 null | null 허용 |
| image.width, height | 3000, 4000 (int, px) | 앱이 보낸 사진의 실제 크기(크롭 전, BE API의 w·h와 같음) | 필수 |
| status | "ok" / "no_person" / "detection_failed" | ok = 1명 이상 찾음. no_person = 사진에 사람 없음. detection_failed = 인식 처리 자체가 실패(재시도 대상) | 필수 |
| people[] | 배열, 최대 5명 | 찾은 사람 전부. 화면에서 큰 순서(height_ratio 내림차순). **작게 찍힌 사람(뒤 배경 행인 등)은 대부분 아예 안 잡힘** | status가 ok가 아니면 빈 배열 |
| person_id | "p0", "p1" | 이 작업 안에서만 쓰는 번호. 큰 사람부터 p0 | 필수 |
| bbox_norm | [왼쪽, 위, 오른쪽, 아래] 0~1 | 사진 전체(크롭 전) 기준 정규화 좌표. 앱은 크롭 영역에 맞춰 변환해 표시 | 필수 |
| height_ratio | 0.75 (0~1) | 사람 키(박스 높이) ÷ 사진 높이 | 필수 |
| confidence | 0.98 (0~1) | 관절 33개의 visibility 평균(MediaPipe가 사람 탐지 점수를 따로 주지 않음). 정확도 확률 아님 | 필수 |
| eligible | true / false | 포즈 따라하기 대상으로 쓸 수 있는지 | 필수 |
| reason | null / "too_small" / "low_visibility" | eligible=false인 이유. too_small = height_ratio 기준 미만, low_visibility = 어깨·팔꿈치·손목 6개 중 보이는 것(visibility ≥ 0.5)이 절반 미만 | eligible=true면 null |
| gesture_preview | {"left": "Victory", "right": null, "two_hand_heart": false} | 선택 화면 참고용 손동작 요약. 값은 Victory / Open_Palm / Closed_Fist / null | 손을 못 찾으면 null |
| pose_ref | "people/p0.json" | 이 사람의 상세 관측(관절 33개·손·표정·마스크 번호). 기존 `pose_info.json`의 user 블록과 같은 형식 | 필수 |
| recommended_person_id | "p0" / null | 자동 추천 인물 = eligible 중 가장 큰 사람(같으면 사진 중앙에 가까운 쪽). **null이면 고를 수 있는 사람이 없음 → 선택 화면 없이 solo** | eligible이 없으면 null |
| policy | min_height_ratio 0.15 등 | 판정 기준값. **임시값**, 데이터 모으며 조정 | 필수 |

## 보내는 JSON ② 포즈 후보 (`pose_candidates.json`)

```json
{
  "schema_version": "micut.pose_candidates/0.2",
  "job_id": "j_20261119_a1b2c3d4e5f6",
  "preset_library_version": "0.6.0",
  "model": "appearance-miku-vrm1",
  "person": {
    "person_id": "p0",
    "mode": "human"
  },
  "scene": {
    "source": "geometry.v5",
    "tags": [
      "seat"
    ]
  },
  "candidates": [
    {
      "candidate_id": "c0",
      "source": "human",
      "relation": "same",
      "combo": {
        "schema": "micut-pose-combo/0.6",
        "base": {
          "id": "B01",
          "params": {}
        },
        "torso": {
          "T07": 19
        },
        "head": {
          "N01": 9,
          "N02": 17,
          "N03": 9
        },
        "arms": {
          "left": {
            "id": "A03",
            "params": {
              "up": 0.012,
              "side": 0.058,
              "fwd": -0.053,
              "elbow": 16
            }
          },
          "right": {
            "id": "A01",
            "params": {}
          }
        },
        "wrists": {
          "left": {
            "id": "W01",
            "params": {
              "faceCamera": 1
            }
          }
        },
        "fingers": {
          "left": {
            "id": "H05",
            "params": {}
          },
          "right": {
            "id": "H01",
            "params": {}
          }
        },
        "gaze": {
          "target": "camera"
        },
        "expression": {
          "id": "E01"
        },
        "meta": {
          "id": "c0",
          "name": "따라하기: 왼손 Victory"
        }
      },
      "requires": {
        "environment": [
          "floor"
        ]
      },
      "mirror": false,
      "observed": {
        "left_arm": "copied",
        "right_arm": "default_low_visibility"
      },
      "fidelity": {
        "left_arm_residual_m": 0.0
      },
      "preserve": [
        {
          "side": "left",
          "part": "fingers",
          "gesture": "peace"
        }
      ],
      "collection_hint": "COL_V",
      "score": 0.8,
      "reason": "사람 관측 상체 + 편안한 양발 서기"
    },
    {
      "candidate_id": "c1",
      "source": "human",
      "relation": "same",
      "combo": {
        "schema": "micut-pose-combo/0.6",
        "base": {
          "id": "B05",
          "params": {}
        },
        "torso": {
          "T07": 19
        },
        "head": {
          "N01": 9,
          "N02": 17,
          "N03": 9
        },
        "arms": {
          "left": {
            "id": "A03",
            "params": {
              "up": 0.012,
              "side": 0.058,
              "fwd": -0.053,
              "elbow": 16
            }
          },
          "right": {
            "id": "A01",
            "params": {}
          }
        },
        "wrists": {
          "left": {
            "id": "W01",
            "params": {
              "faceCamera": 1
            }
          }
        },
        "fingers": {
          "left": {
            "id": "H05",
            "params": {}
          },
          "right": {
            "id": "H01",
            "params": {}
          }
        },
        "gaze": {
          "target": "camera"
        },
        "expression": {
          "id": "E01"
        },
        "meta": {
          "id": "c1",
          "name": "따라하기: 왼손 Victory + 의자에 편하게 앉기"
        }
      },
      "requires": {
        "environment": [
          "floor",
          "seat"
        ],
        "seat_height_m": [
          0.38,
          0.52
        ],
        "seat_ids": [
          2
        ]
      },
      "mirror": false,
      "observed": {
        "left_arm": "copied",
        "right_arm": "default_low_visibility"
      },
      "fidelity": {
        "left_arm_residual_m": 0.0
      },
      "preserve": [
        {
          "side": "left",
          "part": "fingers",
          "gesture": "peace"
        }
      ],
      "collection_hint": "COL_V",
      "score": 0.7,
      "reason": "사람 관측 상체 + 의자에 편하게 앉기"
    },
    {
      "candidate_id": "c2",
      "source": "preset",
      "relation": "same",
      "combo_ref": "COL_V",
      "combo": {
        "schema": "micut-pose-combo/0.6",
        "base": {
          "id": "B01",
          "params": {}
        },
        "gaze": {
          "target": "camera"
        },
        "expression": {
          "id": "E01"
        },
        "meta": {
          "id": "COL_V",
          "name": "브이",
          "status": "시각 검토용",
          "notes": "기존 컬렉션 12종 · v0.6 파츠 조합"
        },
        "arms": {
          "right": {
            "id": "A03",
            "params": {}
          }
        },
        "wrists": {
          "right": {
            "id": "W01",
            "params": {
              "faceCamera": 1
            }
          }
        },
        "fingers": {
          "right": {
            "id": "H05",
            "params": {}
          }
        }
      },
      "requires": {
        "environment": [
          "floor"
        ]
      },
      "preserve": [],
      "collection_hint": "COL_V",
      "score": 0.6,
      "reason": "관측한 손동작과 같은 저장 조합"
    },
    {
      "candidate_id": "c3",
      "source": "preset",
      "relation": "pair",
      "combo_ref": "COL_HALF",
      "combo": {
        "schema": "micut-pose-combo/0.6",
        "base": {
          "id": "B01",
          "params": {}
        },
        "gaze": {
          "target": "camera"
        },
        "expression": {
          "id": "E01"
        },
        "meta": {
          "id": "COL_HALF",
          "name": "반하트",
          "status": "시각 검토용",
          "notes": "기존 컬렉션 12종 · v0.6 파츠 조합"
        },
        "arms": {
          "right": {
            "id": "A03",
            "params": {}
          }
        },
        "wrists": {
          "right": {
            "id": "W01",
            "params": {
              "faceCamera": 1
            }
          }
        },
        "fingers": {
          "right": {
            "id": "H09",
            "params": {}
          }
        }
      },
      "requires": {
        "environment": [
          "floor"
        ]
      },
      "preserve": [],
      "collection_hint": "COL_HALF",
      "score": 0.55,
      "reason": "관측한 손동작과 짝이 되는 다른 포즈"
    },
    {
      "candidate_id": "c4",
      "source": "preset",
      "relation": null,
      "combo_ref": "COL_HEART",
      "combo": {
        "schema": "micut-pose-combo/0.6",
        "base": {
          "id": "B01",
          "params": {}
        },
        "gaze": {
          "target": "camera"
        },
        "expression": {
          "id": "E01"
        },
        "meta": {
          "id": "COL_HEART",
          "name": "완전 하트",
          "status": "시각 검토용",
          "notes": "기존 컬렉션 12종 · v0.6 파츠 조합"
        },
        "coop": {
          "id": "C01",
          "params": {}
        }
      },
      "requires": {
        "environment": [
          "floor"
        ]
      },
      "preserve": [
        {
          "side": "both",
          "part": "coop",
          "gesture": "완전 하트"
        }
      ],
      "collection_hint": "COL_HEART",
      "score": 0.4,
      "reason": "저장 조합(기본 목록)"
    }
  ],
  "failure": null
}
```

공개 사진(`examples/unsplash_v`, 왼손 브이·웃음) 관측에 가상의 좌석 1개(높이 0.449m)를 준 실제 출력. 파일: `examples/pose_candidates.example.json`

### 필드·값 설명 ②

| 필드 | 값 예시·자료형 | 의미·단위·좌표 기준 | 누락 시 처리 |
| --- | --- | --- | --- |
| schema_version | "micut.pose_candidates/0.2" | 형식 버전 | 필수 |
| preset_library_version, model | "0.6.0", "appearance-miku-vrm1" | 조합 ID가 가리키는 프리셋 라이브러리와 모델 | 필수. 라이브러리가 바뀌면 함께 갱신 |
| person | {"person_id": "p0", "mode": "human"} / null | 따라하기 기준 인물. 사람이 없거나, 따라하기 가능한 사람이 없거나, solo면 null | null이면 source "human" 후보 없음 |
| scene | {"source": "geometry.v5", "tags": ["seat"]} | 후보를 만들 때 쓴 장면 정보. source = 기하 형식 버전 또는 "assumed_floor"(기하 없이 바닥 가정). tags = 장면 태그. 사진 내용(CLIP, 1단계 `scene_content.json`): `indoor`/`outdoor`·`night`·`sea`·`sky`·`stage`. 기하 결과: `seat`(좌석 후보 있음)·`wall`(벽 면 있음)·`indoor`(소파·의자·테이블 탐지, 사진 내용으로 실내/실외를 못 정했을 때만). 수동 `--tags`도 합쳐짐. 백엔드 결과의 `tags`로 그대로 쓸 수 있음 | 필수 |
| candidates[] | 배열, score 내림차순, 최대 5개 | 미쿠 포즈 후보. 배치가 이 중 하나를 고르고 위치를 정함. 종류(source·relation)마다 최고 1개를 먼저 넣고 남는 자리를 점수순으로 채움 → 따라하기 변형만으로 다 차지 않음 | 빈 배열이면 failure 확인 |
| candidate_id | "c0" | 이 작업 안의 후보 번호. 배치가 고른 후보를 IK에 넘길 때 이 ID와 combo를 그대로 전달 | 필수 |
| source | "human" / "preset" / "song" / "scene" | human = 사람 관측을 미쿠 체형에 맞게 변환, preset = 저장 조합, song = 장면 태그에 맞는 노래 상징 포즈(저장 조합 MV01~15), scene = 단독샷 부품 조합(손짓 × 서는 자세 × 표정·고개, 장면 태그로 고름. 규칙 표 `data/compose_rules.json`, `combo.meta.id`는 `compose:손짓이름`) | 필수 |
| relation | "same" / "pair" / null | 사람 포즈와의 관계. same = 같은 포즈(따라하기, 같은 손동작의 저장 조합), pair = 짝이 되는 다른 포즈(브이 ↔ 반하트·손 인사 등, 임시 표), null = 관계 없음(기본 목록, 노래 포즈, 부품 조합) | 필수 |
| combo_ref | "COL_V" | source가 preset·song일 때 원본 저장 조합 ID. combo에는 제작용 `camera`·`reference`만 빼고 그대로 넣음 | human이면 없음, scene이면 null |
| combo | `micut-pose-combo/0.6` 객체 | **실제 포즈.** 임성진님 프리셋 라이브러리 형식 그대로. 좌표 규약도 라이브러리 convention(캐릭터 기준 좌우, +X = 캐릭터 왼쪽, +Y 위, +Z 앞, m·deg) | 필수 |
| requires.environment | ["floor"] / ["floor", "seat"] / ["seat"] | 이 후보에 필요한 지지면. combo.base의 environment를 그대로 옮김 | 필수 |
| requires.seat_height_m | [0.38, 0.52] | 앉기 후보일 때 쓸 수 있는 좌석 높이 범위(B05·B07 seatHeight 범위). 배치가 기하 좌석 후보와 비교 | 앉기가 아니면 없음 |
| requires.seat_ids | [2] | 기하 `candidates.seats[]` 중 높이가 범위에 드는 좌석 id. 테이블 상판(`on_object: "table"`)은 제외. 참고용이며 실제 좌석 선택은 배치 | 앉기가 아니면 없음 |
| requires.wall, surface_ids | true, ["wall_1"] | 벽에 기대는 조합일 때만(지금은 저장 조합 MV09). surface_ids = 기하 `surfaces[]` 중 kind가 wall인 면의 id. 벽 면이 없는 장면에서는 이 후보를 안 냄 | 없으면 벽 불필요 |
| mirror | false | human일 때 좌우 반전 여부. false = 사람 왼팔 → 미쿠 왼팔 | human이면 필수. **기본값 팀 확인 필요**(킥오프는 거울) |
| observed | {"left_arm": "copied", "right_arm": "default_low_visibility"} | human일 때 부위별 처리. copied = 관측 복사, default_low_visibility = 관절이 가려져 기본 팔(A01)로 채움, coop = 양손 하트라 협동 세트가 양팔을 소유 | human이면 필수 |
| fidelity | {"left_arm_residual_m": 0.0} | 관측 손 위치와 프리셋으로 표현한 손 위치의 차이(미쿠 크기 기준 m). 프리셋 조절 범위를 넘으면 커짐. 관측한 팔만 있음 | human이면 필수 |
| preserve | [{"side", "part", "gesture"}] | IK 보정 때 지켜야 할 특징(브이 손가락, 하트 등) | 없으면 빈 배열 |
| collection_hint | "COL_V" | 이 포즈가 해당할 수 있는 컬렉션 카드. 카드 획득 확정 아님 | 해당 없으면 null |
| score | 0.8 (0~1) | 규칙 점수(임시): human 0.9에서 팔 오차·가려진 팔·사람 자세와 다른 기본 자세만큼 감점, song 0.7, 손동작과 어울리는 preset 0.6, scene 0.5 + 맞는 장면 태그마다 0.05, 그 외 preset 0.4. 배치가 고를 때 참고. 최종 선택은 배치 | 필수 |
| reason | string | 사람이 읽는 이유 | 필수 |
| failure | null / {"code", "message"} | 후보가 하나도 없을 때만. code: NO_SUPPORT(서거나 앉을 곳 없음) | 후보가 있으면 null |

### 사람 관측 → 조합 변환 규칙

| 관측 | 조합 |
| --- | --- |
| 팔(어깨·팔꿈치·손목) | 손목 위치를 미쿠 몸 기준 [바깥, 위, 앞]으로 바꿈 → **기본 손 위치가 가장 가까운 팔 프리셋**(A01~A13) → 남는 차이를 up·side·fwd(+ 어깨 기준 프리셋은 reach)로, 프리셋별 허용 범위 안에서. 넘는 만큼은 fidelity에 기록 |
| 크기 변환 | 미쿠 팔 길이 0.398m ÷ (사람 몸통 길이 × 1.1). 사람 팔 길이는 MediaPipe 측정이 흔들려서 안 씀. 0.398은 저장 조합 MV01·MV06·MV08의 "팔 길이 초과" 기록에서 역산한 값 |
| 기준점 | 어깨 = 어깨 관절, 머리 = 양 귀 중점에서 8cm 아래, 가슴 = 엉덩이~어깨의 60% 지점, 엉덩이 = 양 엉덩이 중점. **미쿠 뼈 위치를 몰라서 근사** |
| 앞뒤(깊이) | MediaPipe가 손을 실제보다 앞으로 재는 편이라, 프리셋을 고를 때 "관측이 프리셋보다 더 앞"인 차이는 30%만 반영(반대 방향은 그대로). A02(뒤로 빼기)는 따라하기에서 제외 |
| 관절 visibility < 0.5 | 해당 팔은 A01(편하게 내리기) |
| 손동작 Victory / Open_Palm / Closed_Fist / 없음 | 손가락 H05 / H02 / H04 / H01. Victory는 손목 W01 faceCamera, 접촉 프리셋(A05 볼콕·A07 턱 아래·A12 허리)은 안 씀 |
| 양손 하트 | coop C01 (양팔·손을 협동 세트가 대신함) |
| 두 손 모음(손목 사이 13cm 이하, 어깨 아래) | coop C04(가슴 앞) 또는 C05(골반 앞), `gap` = 관측 간격 |
| 표정 happy / surprised / 그 외 | E01(웃음 점수 0.7 이상이면 E11) / E06 / E00. angry·sad는 대응 프리셋이 없어 E00 |
| 큰 자세(하체) | 관측이 아니라 **장면**으로 정함: 바닥 → B01, 좌석 높이 0.38~0.52m → B05, 0.62~0.82m → B07. 기하 결과가 없으면 바닥이 있다고 가정. 사람이 앉아 있으면(양 무릎 130° 미만) 앉기 후보를 먼저 |
| 시선 | camera |
| 팔꿈치 방향 | 관측 팔꿈치가 프리셋 기본 방향(pole)에서 어깨→손 축 둘레로 돈 각도 → `elbow`(±60°). **+ = 바깥/위로 가정**(라이브러리 설명 기준, 엔진에서 확인 필요). 편 팔은 생략 |
| 몸통 옆 기울임 | 화면에서 본 어깨 중점–엉덩이 중점 기울기 → `torso.T07`(±20°, + = 미쿠 왼쪽으로 가정). 5° 미만은 생략 |
| 고개 | 얼굴 인식의 회전 값(`face.head_deg`, 카메라 기준) → `head.N01`(좌우 회전)·`N02`(기울임, 몸통 기울임을 뺀 값)·`N03`(들기/숙이기). + = 왼쪽/위로 가정. 5° 미만 생략, 범위 밖은 자름 |
| 아직 안 옮기는 것 | 손목 회전, 몸통 앞뒤 숙임(T06, MediaPipe 깊이 오차가 큼), 다리 |

저장 조합 후보: 관측한 손동작과 같은 조합(브이 → COL_V·COL_GYARU, 하트 → COL_HEART·COL_HALF, 손바닥 → COL_WAVE), 짝이 되는 다른 조합(브이 → COL_HALF·COL_WAVE, 하트 → COL_V, 손바닥 → COL_V·COL_MIKU. 임시 표), 그다음 기본 목록. 서기 조합과 벽 기대기 조합(벽 면이 있을 때)만 내보내고, 공중(B13)·앉기 저장 조합은 보류.

단독샷 부품 조합(사람이 없거나 solo일 때): 손짓 9종(손 인사, 허리에 손 + 브이, 가슴 앞 두 손 모으기, 양팔 벌리기, 하늘 가리키기, 손 내밀기, 토끼 귀, 몸 앞 낮게 두 손 모으기, 카메라 가리키기) × 서는 자세(B01~B03, 좌석이 있으면 앉기) × 분위기(표정·고개). 장면 태그와 맞는 손짓이 앞으로 옴. 조합 4개 + 저장 조합 1개(+ 태그가 맞으면 노래 포즈). 규칙 값은 임시.

## 함께 보내는 파일

| 파일 | 형식 | 내용 | JSON과의 연결 |
| --- | --- | --- | --- |
| people.json | JSON | 인물 목록(① ) | — |
| people/p0.json … | JSON | 인물별 상세 관측: 관절 33개(1024 작업 해상도 px + MediaPipe 3D), 손동작, 표정, `mask_value`. 기하 결과를 함께 넣으면 바닥 기준 위치(`world`)도 포함 | people[].pose_ref |
| pose_info.json | JSON | 추천 인물 1명의 상세(11/9에 공유한 형식 그대로) | recommended_person_id |
| people_mask.png | uint8, 작업 해상도 | 픽셀값 = 인물 번호 + 1(p0 = 1), 0 = 사람 아님. **선택 안 된 사람도 포함**(가림·충돌용) | people[].person_id |
| scene_content.json | JSON | 사진 내용 태그(CLIP): tags, 그룹별 확률, error | pose_candidates의 scene.tags에 합쳐짐 |
| pose_candidates.json | JSON | 포즈 후보(②) | — |
| pose_check.jpg | JPG | 확인용: 관절·손·얼굴 인식 결과 그림 | 없음(사람 확인용) |
| pose_candidates_check.jpg | JPG | 확인용: 사진 옆에 후보별 막대 인형(정면·옆). 실제 미쿠 렌더가 아니라 손·팔꿈치 위치 확인용 | 없음(사람 확인용) |

작업 해상도와 좌표 규칙은 기하(`spatial_info.json`)와 같음: EXIF 회전 적용 → 긴 변 1024 → 같은 fx 계산. 같은 사진이면 관절 픽셀과 depth.npy가 1:1로 겹침.

## 실행 방법과 종료 코드 (통합 스크립트·BE용)

앱에서 따라 할 사람을 고르는 흐름(백엔드 연결 형식 2026-11-18 초안)에 맞춰 **두 단계로 나눠 부름**. 두 단계는 같은 결과 폴더(`--out`)를 씀.

```
# 1단계: 인식만 → people.json을 백엔드로 (앱이 인물 선택 화면을 그림)
python run_human.py --stage people --photo <원본 사진> --out <결과 폴더> [--geo <기하 결과 폴더>] [--job-id <작업 ID>]   # + 사진 내용 태그 scene_content.json

# 2단계: 사용자가 고른 뒤 후보 생성 (인식을 다시 하지 않음)
python run_human.py --stage candidates --out <같은 결과 폴더> --person p0 [--geo <기하 결과 폴더>] [--job-id <작업 ID>]   # 따라하기
python run_human.py --stage candidates --out <같은 결과 폴더> --solo   [--geo …] [--job-id …]                            # 따라하지 않기

# (테스트·데모용) 두 단계를 한 번에, 추천 인물 자동 선택
python run_human.py --photo <원본 사진> --out <결과 폴더> [--geo …] [--job-id …]
```

- **선택 화면을 띄울지**: `people.json`의 `recommended_person_id`가 `null`이면(사람이 없거나 전원 너무 작음·가려짐) 선택 없이 바로 `--solo`. 아니면 선택 화면을 띄우고 고른 결과를 `--person pN` 또는 `--solo`로 넘김. 고를 수 있는 사람은 `eligible: true`인 사람만.
- `--geo`: 1단계는 기하 결과가 있으면 바닥 기준 위치(`world`)를 계산하고, 없어도 됨(기하와 동시에 돌려도 됨). 2단계는 기하 결과가 있어야 좌석·벽에 맞는 후보가 나옴. 사진과 기하 결과의 작업 해상도가 같아야 함.

| 종료 코드 | 뜻 | 마지막 출력 줄 | BE 에러 코드(제안) |
| --- | --- | --- | --- |
| 0 | 1단계: 인식 끝. **사람이 없어도 0** | `RESULT people=ok count=2 recommended=p0` / `RESULT people=no_person count=0 recommended=none` | 없음 |
| 0 | 2단계: 후보 1개 이상 | `RESULT people=ok person=p0 candidates=5 failure=none` / `… person=none …`(solo) | 없음(다음 단계로) |
| 2 | 2단계: 후보 없음(서거나 앉을 곳을 못 찾음) | `… candidates=0 failure=NO_SUPPORT` | `NO_VALID_CANDIDATE` |
| 1 | 그 밖의 오류(파일 없음, 없는 인물, 사진·기하 크기 불일치, 인식 처리 실패) | 없음(표준 오류에 내용) | `INTERNAL_ERROR` |

- 사람이 없으면 실패가 아니라 단독샷으로 진행하므로 `PERSON_NOT_FOUND`·`FOOT_LOW_CONFIDENCE`는 이 단계에서 내지 않음.
- 처리 시간(노트북 CPU): 첫 실행 약 10초(MediaPipe·CLIP 모델 읽기 포함), 같은 프로세스에서 이어서 부르면 장당 약 0.5~0.8초(그중 사진 내용 태그 0.1초).
- 사진 내용 태그에는 torch·open_clip(CPU판 약 520MB)과 CLIP 모델(약 580MB, 처음 실행 때 `models/clip/`에 받음)이 필요. GPU 불필요. 없거나 실패하면 태그 없이 진행하고 `scene_content.json`의 `error`에 기록(실패로 보지 않음). 서버에 상주시키려면 `run_human.detect_people()`, `run_human.make_candidates()`를 함수로 호출.
- BE가 받는 crop 좌표는 지금 AI 스크립트에 전달되지 않아서 쓰지 않음. `bbox_norm`은 사진 전체 기준.

## 받는 파트와 확인할 사항

**배치 (정성윤님)**
- 후보를 고른 뒤 IK에 넘길 때 `candidate_id` + `combo`를 그대로 넘기면 되는지. 지금 IK JSON은 `pose_id: "stand_natural"` 형식이라 조합 형식으로 바뀌어야 함.
- `requires.environment` / `seat_height_m`으로 기하 좌석 후보와 맞추는 방식이 괜찮은지.
- 선택 안 된 사람을 장애물로 쓸 때 `people_mask.png`면 충분한지.

**IK·렌더 (조민재님)**
- 조합(combo)을 실제 관절 회전으로 적용하는 걸 VRM 경로에서 직접 하는지, 임성진님 앱의 엔진을 가져다 쓰는지.

**프리셋 (임성진님)**
- 라이브러리 JSON 파일(v0.6.0 원본)을 저장소나 파일로 받을 수 있는지. 노션 스냅샷만으로는 코드에서 읽기 어려움.
- **미쿠 뼈 위치**(어깨·머리·가슴·엉덩이 기준점, 팔 길이) 또는 VRM 파일. 지금은 근사값으로 팔 프리셋을 고름.
- 사람 따라하기용으로 팔 오프셋 허용 범위(프리셋별 ±0.03~0.15m)를 넘는 "자유 손 목표" 타입을 조합에 추가할 수 있는지.
- 단독샷 부품 조합 규칙(`data/compose_rules.json`) 검토.

**앱·BE (PM 경유)**
- 인물 선택 흐름은 백엔드 연결 형식 초안(11/18)대로 구현함(위 "실행 방법과 종료 코드"). 통합 스크립트가 두 단계를 나눠 부르는지, 두 단계 사이에 결과 폴더를 유지하는지 확인 필요.
- 결과의 `tags`: `pose_candidates.json`의 `scene.tags`를 그대로 쓰면 됨(IK 문서에는 "만드는 주체 미정"으로 남아 있음).

**전체**
- `mirror` 기본값(같은 쪽 / 거울).
- 최종 결과 파일(result.json) 형식이 두 가지 초안으로 나뉘어 있음: IK 문서(`micut.result/0.1`, `placement.pose_id`)와 백엔드 연결 형식(11/18, `pose.pose_id`·`card_id`·`person`). 한쪽으로 맞춰야 함.

## 변경 기록

| 날짜 | 버전 | 수정 내용 | 확정 여부 |
| --- | --- | --- | --- |
| 11/9 | pose_info 1차 | 1명 관절 33개·발·키·손동작·표정·마스크, 기하 결과로 바닥 기준 위치 (`MICUT-human` 저장소) | 구현됨 |
| 11/16 | people 0.1 / pose_candidates 0.2 | 인물 목록·선택 형식, 포즈 후보를 프리셋 조합 형식으로 정리 | 미확정 (배치·프론트 확인 대기) |
| 11/16 | 같은 버전, 1차 구현 | 코드 출력에 맞춰 수정: `scene`, `requires.seat_ids`·`wall`, source에 song·scene, `reach` 파라미터, confidence 정의, 변환 규칙 구체화 | 구현됨 · 필드명 미확정 |
| 11/17 | 같은 버전 | 후보에 `relation`(same/pair), 장면 태그 자동 부여(seat·wall·indoor), 벽 기대기 조합과 `requires.surface_ids`, 종류별 1개 우선 선택, 두 손 모음 → C04·C05 | 구현됨 |
| 11/17 | 같은 버전 | 따라하기 후보에 `elbow`·`torso.T07`·`head.N01~N03` 추가, 인물 상세에 `face.head_deg`, 한 줄 실행 `run_human.py`와 종료 코드, 확인 그림 `pose_candidates_check.jpg` | 구현됨 · 부호 가정은 엔진 확인 필요 |
| 11/19 | 같은 버전 | 사진 내용 태그(CLIP) → `scene.tags`, 1단계 결과에 `scene_content.json`(태그·그룹별 확률·오류). 단독샷은 부품 조합 후보(`source: "scene"`, `combo_ref: null`) 4개 + 저장 조합 | 구현됨 · 태그 기준값·조합 규칙 임시 |
| 11/19 | 같은 버전 | 실행을 두 단계로 분리(`--stage people` → 앱에서 인물 선택 → `--stage candidates --person pN \| --solo`), 고를 사람이 없으면 solo | 구현됨 · 백엔드 연결 형식 11/18 초안 기준 |
