# micut-presets

MiCut 미쿠 포즈 프리셋의 **원본 데이터 저장소**입니다. 파츠 라이브러리, 저장 조합 28개(MV 15 + 컬렉션 12 + 추가 레퍼런스 EX 1), 카드 ID 매핑, 미쿠 실측 뼈 위치, IK·렌더용 최종 관절값(baked)을 한곳에 둡니다. Notion 스냅샷이나 손으로 옮긴 사본 대신 이 저장소를 읽어 주세요.

- 현재 버전: **0.6.5** (`VERSION`, 2026-11-18)
- 모델: Appearance Miku / VRM 1.0, SHA256 `d82699d2a913397d9761614c917a6305a6121f8654623c1197dcf3a13381a789` (모델 파일은 저장소에 없음)
- 생성 도구: 프리셋 작업창 v0.6 (three.js 0.186.1 + @pixiv/three-vrm 3.5.5). 작업창 원본 위치는 PM 로컬 `output/vrm-preset-workshop-2026-11-12/v0.6.0/`

## 폴더

| 경로 | 내용 | 주로 쓰는 사람 |
|---|---|---|
| `library/library.json` | 파츠 라이브러리: 기본 자세 B, 골반·몸통 T, 다리 L, 팔 A, 손목 W, 손가락 H, 머리 N, 협동 세트 C, 표정 E. 각 파츠의 조절값 이름·단위·범위·약/중/강 | Pose(후보 생성) |
| `library/PARTS.md` | 위 라이브러리를 사람이 읽기 좋게 펼친 표 | 모두 |
| `library/presets.json` | **library.json + 조합 28개를 한 파일로 합친 것**(`combos` 키). Pose repo `data/presets_v060.json`과 같은 구조라 그 파일을 이걸로 바꾸면 됨. 생성 파일이므로 직접 고치지 않음 | Pose |
| `combos/MV01~15.json`, `combos/COL_*.json`, `combos/EX01.json` | 저장 조합 28개 (`micut-pose-combo/0.6`). EX는 곡·카드에 속하지 않는 추가 레퍼런스 포즈 | Pose, 백엔드 |
| `combos/index.json` | 조합 목록(ID·이름·파일·검수 상태) | 모두 |
| `combos/card_ids.json` | 조합 ID → 백엔드 card_id. MV·EX는 `null` | 백엔드, Pose |
| `reference/miku_body.json` | 미쿠 실측 치수(`{value, basis}` 형식). Pose repo `data/miku_body.json`을 이걸로 바꾸면 됨 | Pose(팔 매칭·미리보기) |
| `reference/miku_bones.json` | 뼈 51개 월드 위치(기본 서기·T자 rest)와 팔 파츠 기준점 | 필요할 때 |
| `baked/poses.json` | 28개 조합을 엔진으로 풀어 낸 **최종 관절값** + 모델 전용 raw 뼈·모프 | IK/렌더 |
| `baked/normalized-poses.json` | 위에서 정규화 휴머노이드 값만 뽑은 가벼운 버전 | IK/렌더 |
| `baked/apply-pose.mjs` | three-vrm에 baked 포즈를 적용하는 예시 | IK/렌더 |
| `baked/verification.json` | 추출 검증 결과 + 추출에 쓴 작업창 원본 파일 SHA256 | IK/렌더 |
| `tools/combo-to-pose/` | **조합 → pose_ref 변환기**. 사진마다 새로 만든 조합(사람 따라하기·단독샷 조합)을 IK가 받는 뼈 회전값 파일로 굽는 도구. 사용법은 그 폴더 README | Pose |
| `previews/<ID>.png` | 추출 때 찍은 정면 이미지 | 모두 |
| `references/` | 사용자 제공 레퍼런스 이미지(EX 조합용). MV 레퍼런스는 Figma에 있음 | 모두 |
| `manifest.json` | 이 저장소 모든 파일의 SHA256 | 모두 |

## 바로 쓰는 법

- **Pose(후보 생성):** Pose repo의 `data/presets_v060.json` → `library/presets.json`, `data/miku_body.json` → `reference/miku_body.json`으로 바꾸면 됩니다. 2026-11-19 Pose repo 최신 코드의 `tests/test_candidates.py`가 이 두 파일로 전부 통과했습니다. 조합이 28개라 `data/song_poses.json`에 없는 EX01은 곡 태그 없이 저장 조합으로만 쓰입니다.
- **IK/렌더:** `python tools/import_preset_poses.py <이 repo>/baked/poses.json` → `poses/<ID>.json` 28개. IK repo(feat/vrm-render) 스크립트로 변환되는 것을 확인했습니다. 같은 모델(SHA256 위)일 때만 적용됩니다.
- **백엔드:** `combos/card_ids.json`의 `map`.

## 조합 파일 형식 (`micut-pose-combo/0.6`)

조합은 **부분 조합**입니다. 적힌 슬롯만 기본값(`B01` 서기, 양팔 `A01`, 손목 `W05`, 손가락 `H01`, 표정 `E00`)을 덮어씁니다.

```json
{
  "schema": "micut-pose-combo/0.6",
  "base":   {"id": "B02", "params": {"supportSide": 1, "shift": 0.03}},
  "torso":  {"T06": 6},
  "legs":   {"left": {"id": "L01", "params": {"kneeIn": 0.04}}},
  "arms":   {"right": {"id": "A10", "params": {"side": 0.10, "up": -0.06}}},
  "wrists": {"right": {"id": "W01", "params": {"faceCamera": 1}}},
  "fingers":{"right": {"id": "H05", "params": {"vSpread": 26}}},
  "head":   {"N02": 8},
  "coop":   {"id": "C08", "params": {"side": -1, "hold": 0.3}},
  "gaze":   {"target": "camera"},
  "expression": {"id": "E11"},
  "meta":   {"id": "COL_LEEK", "name": "...", "status": "...", "remaining": "수정 이유·남은 한계"}
}
```

- 좌우는 항상 **캐릭터 기준**입니다. 좌표는 +X 캐릭터 왼쪽, +Y 위, +Z 캐릭터 앞, 단위는 m와 도입니다.
- `params`의 키, 범위, 약·중·강 값은 `library.json`의 해당 파츠 `controls`에 있습니다. 범위를 벗어난 값은 엔진이 잘라냅니다.
- `torso`와 `head`는 `{파츠ID: 값}` 형태입니다. 예: `T06` 몸통 숙임(도), `N02` 고개 기울임(도).
- `coop`(협동 세트)는 정해진 슬롯을 차지합니다. 예를 들어 C08 대파는 손목·손가락만 차지하고, 팔은 자유롭게 고릅니다. 세트마다 차지하는 슬롯은 `library.json`의 `coop.<ID>.arms / wrists / fingers`에 있고, `null`이면 차지하지 않습니다.
- MV·EX 조합에 있는 `reference`(Figma 노드·메모·이미지)와 `camera`(`front`, `upper`, `high`=위에서 내려다봄 등)는 참고용입니다. 관절 계산에는 쓰이지 않습니다.
- 조합 → 관절 계산은 작업창 엔진(`engine.js`)이 합니다. 엔진 없이 관절값이 필요하면 `baked/`를 쓰세요.

## baked 포즈 (IK/렌더)

- `bones`: VRM **정규화 휴머노이드** 회전입니다. 부모 기준, rest 대비, quaternion `[x,y,z,w]`. 적용은 `vrm.humanoid.setNormalizedPose()`로 합니다. raw Blender 뼈에 직접 넣으면 축과 rest가 달라 재현되지 않습니다.
- `hips_position`: 정규화 hips의 rest 대비 이동량(m)입니다. 월드 좌표가 아닙니다.
- `raw_bone_transforms`: 같은 모델의 실제 Bone 노드 절대 변환입니다. 치마·머리카락·팔토시 보정까지 맞출 때 `humanoid.update()` 다음에 적용합니다.
- `expression` / `raw_morphs` / `mesh_morphs`: VRM 표정 가중치, 모델 원본 모프, 메시별 최종 모프입니다.
- `root_transform`: 작업창에서 쓴 모델 루트 변환입니다(발바닥 접지 보정 포함). 새 장면에 배치할 때 그대로 겹쳐 적용하지 마세요.
- 검증(`verification.json`): 28개 모두 초기화 후 재적용 오차 0, 정면 렌더 픽셀 일치. `apply-pose.mjs`로 다시 적용한 결과도 픽셀 일치(`helper-verification.json`).

```js
import {applyExportedPose} from './baked/apply-pose.mjs';
const poses = await fetch('./baked/poses.json').then(r => r.json());
if (vrm.lookAt) vrm.lookAt.autoUpdate = false;
applyExportedPose(vrm, poses.COL_LEEK, {applyRawCorrections: true});
```

- 대파(C08)는 별도 소품이라 baked 관절값만으로는 대파 메시가 생기지 않습니다. 잡는 위치는 `combo.coop.params`(`tilt`, `hold`)를 참고하세요.

## 미쿠 실측 치수 (`reference/miku_body.json`)

`data/miku_body.json`(추정값)과 **같은 키와 형식**이라 파일만 바꾸면 됩니다(Pose repo 테스트로 확인). 주요 차이는 아래와 같습니다.

| 키 | 기존 추정 | 실측 |
|---|---|---|
| height | 1.58 | 1.540 (머리카락·헤드셋 포함) |
| arm_length | 0.398 | 0.4035 (위팔 0.2177 + 아래팔 0.1858) |
| shoulder_y | 1.24 | 1.2307 |
| head_anchor_y | 1.33 | 1.3039 |
| chest_anchor_y | 1.09 | 1.1273 |
| hips_anchor_y | 0.74 | 0.6291 |
| knee_y / ankle_y | 0.42 / 0.06 | 0.4483 / 0.0889 |

뼈 51개 위치(`bones_standing`, `bones_rest`)와 팔 파츠 기준점(`anchors`)은 `reference/miku_bones.json`에 따로 있습니다.

## 카드 ID (`combos/card_ids.json`)

`COL_GYARU→gyaru_peace`, `COL_V→v_sign`, `COL_HALF→half_heart`, `COL_HEART→full_heart`, `COL_WAVE→wave`, `COL_MIKU→miku_arms`, `COL_KISS→kiss`, `COL_CHEEK→cheek_poke`, `COL_FLOWER→flower_pose`, `COL_GDG→gdg_pose`, `COL_ALIEN→alien_fingers`, `COL_LEEK→leek`. MV01~MV15와 EX01에는 카드가 없습니다.

## 버전 규칙

- `MAJOR.MINOR.PATCH`를 `library.json`의 `version`, `VERSION` 파일, git 태그 `vX.Y.Z`에 똑같이 적습니다.
- **PATCH** (0.6.4 → 0.6.5): 조합 값 수정, 파츠·조절값 **추가**. 기존 ID와 키의 의미는 그대로라 읽는 코드를 고칠 필요가 없습니다.
- **MINOR** (0.6 → 0.7): 파츠 ID 삭제·이름 변경, 조절값 의미·단위 변경, 조합 스키마 변경(`schema`가 `micut-pose-combo/0.7`이 됨). 읽는 코드를 확인해야 합니다.
- baked 포즈는 조합이나 엔진이 바뀔 때마다 다시 추출합니다. `baked/verification.json`의 `sources`에는 추출에 쓴 작업창 파일(조합 파일 하나하나 포함)의 SHA256이 들어 있어, 어느 원본에서 나온 값인지 확인할 수 있습니다.
- 바뀐 내용은 `CHANGELOG.md`에 적습니다. 특정 버전에 고정하려면 태그(`v0.6.5`)를 참조하세요.
