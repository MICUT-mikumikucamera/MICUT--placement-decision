# 평가용 공개 사진 출처

평가용 공개 사진 30장. 전부 Unsplash에서 받았고 Unsplash License(자유 사용)이며, 사진 파일(`photos/pub_*.jpg`)은 저장소에 올리지 않는다.

- 받는 법: `curl -L -o photos/pub_<ID>.jpg "https://unsplash.com/photos/<ID>/download?force=true&w=2400"`
- 좌우는 사진 속 사람 본인 기준. "보이는 내용"은 사진을 눈으로 보고 적은 것(2026-11-16~17 확인).
- split: 종류마다 받은 순서대로 약 2/3 `tune`, 1/3 `test` (tune 20, test 10). `test`는 마지막에 한 번만 채점.

| 파일 | 종류 | split | 사진가 | URL | 보이는 내용 |
|---|---|---|---|---|---|
| pub_MMVf7PC4ljE.jpg | 1명 | tune | Tong Nguyen van | https://unsplash.com/photos/MMVf7PC4ljE | 아이 1명, 정면, 전신(계단 위, 위에서 내려다본 각도). 오른손 브이, 왼손 브이(둘 다 어깨 높이). 웃음. 서 있음. 실외. |
| pub_rHxz88h1TFg.jpg | 1명 | tune | Jeferson Santu | https://unsplash.com/photos/rHxz88h1TFg | 1명, 정면, 전신. 돌난간에 앉아 다리 꼼. 오른손 브이, 왼손 브이(어깨 높이). 선글라스, 웃음. 실외. |
| pub_Ys1EFLymamI.jpg | 1명 | tune | Timur Shakerzianov | https://unsplash.com/photos/Ys1EFLymamI | 주인공 남자 1명, 정면, 전신, 서 있음. 왼손 편 손바닥(머리 높이로 들어 흔듦), 오른손은 허리·허벅지에 댐(동작 없음). 옅은 웃음. 배낭. 뒤에 등 돌린 행인 1명이 전신으로 같이 찍힘. 실외. |
| pub_XiV0nDf_eJU.jpg | 1명 | tune | Karabo Mdluli | https://unsplash.com/photos/XiV0nDf_eJU | 남자 1명, 정면, 전신, 서 있음. 오른팔을 머리 위로 곧게 뻗고 손가락 편 손바닥, 왼손은 내림(없음). 고개를 들어 위를 봄, 역광이라 표정 잘 안 보임. 실외. |
| pub_BCt-fJ9Q8fM.jpg | 1명 | tune | jens schwan | https://unsplash.com/photos/BCt-fJ9Q8fM | 여자 1명, 정면, 전신, 서 있음. 왼팔을 머리 위로 올리고 손을 눕혀 폄(손바닥 아래쪽), 오른손은 허리 앞에서 휴대폰을 듦. 선글라스, 웃음. 분수 앞, 실외. |
| pub_lXnp0YQpEUs.jpg | 1명 | tune | Alin Gavriliuc | https://unsplash.com/photos/lXnp0YQpEUs | 남자 1명, 정면, 전신, 서 있음. 양팔을 옆으로 벌림(어깨보다 조금 아래), 양손 편 손바닥. 웃음(작아서 확실치 않음). 가로 사진이고 사람 키가 화면 높이의 약 45%. 실외. |
| pub_b8zVopl_WDA.jpg | 1명 | tune | RETRATO DEPORTIVO | https://unsplash.com/photos/b8zVopl_WDA | 남자 1명, 정면, 전신, 서 있음. 양팔을 머리 위로 V자로 올림, 오른손 주먹, 왼손 주먹. 눈 감고 웃음. 번호표·메달. 오른쪽 가장자리에 다른 사람 팔 일부가 걸침. 실외. |
| pub_DgplTCPzHDc.jpg | 1명 | tune | Brian Wangenheim | https://unsplash.com/photos/DgplTCPzHDc | 여자 1명, 정면, 전신, 서 있음. 왼손 허리에 댐, 오른손 내림(없음). 안 웃음. 배경이 어둡고 발 쪽이 그늘. 실외. |
| pub_qU5JIJXKAZo.jpg | 1명 | tune | Michael Kyule | https://unsplash.com/photos/qU5JIJXKAZo | 여자 1명, 정면, 전신, 서 있음. 양손을 골반 앞 바지 허리에 댐(없음). 안 웃음. 뒤에 주차된 차. 실외. |
| pub_qBwV3-33gok.jpg | 1명 | tune | Apostolos Vamvouras | https://unsplash.com/photos/qBwV3-33gok | 여자 1명, 뒷모습, 전신(발끝은 바위에 조금 가림), 서 있음. 양팔을 머리 위로 올려 양손 하트. 얼굴 안 보임. 바닷가 바위 위, 실외. |
| pub_SN0tgealyys.jpg | 1명 | test | Joni Lin | https://unsplash.com/photos/SN0tgealyys | 여자 1명, 정면, 허벅지 위까지만 보임(전신 아님), 서 있음. 양팔을 머리 위로 올려 손끝을 맞댄 하트(손가락을 붙인 양손, 팔 전체가 하트 모양). 입 벌리고 웃음. 배경에 흐린 사람 2명. 실외 카페. |
| pub_dx-ydx8FJwI.jpg | 1명 | test | McFollis | https://unsplash.com/photos/dx-ydx8FJwI | 여자 1명, 정면, 전신, 서 있음. 양손을 가슴 높이로 들고 느슨하게 말아 쥠(꽉 쥔 주먹은 아님, 오른손은 손가락이 조금 펴짐). 크게 웃음. 스튜디오(실내). |
| pub_8U7HZ0BiAKE.jpg | 1명 | test | Golf Modz | https://unsplash.com/photos/8U7HZ0BiAKE | 남자 1명, 정면(몸은 비스듬), 전신. 의자에 앉아 다리를 앞으로 뻗음. 양손은 허리·무릎 근처에 둠(없음). 안 웃음. 스튜디오(실내). |
| pub_Kkof6AgLPIQ.jpg | 1명 | test | Nick Pliahas | https://unsplash.com/photos/Kkof6AgLPIQ | 여자 1명, 정면, 전신. 라탄 의자에 앉아 다리 꼼(위에서 내려다본 각도). 오른팔은 의자 등받이에 걸침, 왼손은 무릎 위(둘 다 없음). 안 웃음. 스튜디오(실내). |
| pub_IODEOz4kDTA.jpg | 1명 | test | Good Faces | https://unsplash.com/photos/IODEOz4kDTA | 남자 1명, 정면, 전신, 서 있음. 오른손은 허리 앞(엄지를 주머니에 건 듯), 왼손은 주머니 속(안 보임). 옅은 웃음. 골목, 실외. |
| pub_-2zu2EMmV7E.jpg | 여러 명 | tune | Captian Jayu | https://unsplash.com/photos/-2zu2EMmV7E | 남자 2명, 전신, 서 있음(계단 위, 아래에서 올려 찍음). 왼쪽 사람: 오른손 허리, 왼팔은 친구 어깨에 올림, 다리 꼼, 옆을 봄. 오른쪽 사람: 오른손 내림, 왼손 허리. 둘 다 손동작 없음, 안 웃음. 실외. |
| pub_LfZ3hHVO9q8.jpg | 여러 명 | tune | Nate Bash | https://unsplash.com/photos/LfZ3hHVO9q8 | 남자 3명, 전신, 나란히 서 있음(서로 안 붙음). 가로 사진, 사람 키가 화면 높이의 약 70%. 왼쪽: 한 손을 배 앞에 듦(없음), 옆을 봄. 가운데: 양팔 내림, 선글라스, 정면. 오른쪽: 옆모습, 양팔 내림. 셋 다 손동작 없음, 안 웃음. 실외. |
| pub_SnCm_7QqPNk.jpg | 여러 명 | tune | Felipe Souza | https://unsplash.com/photos/SnCm_7QqPNk | 여자 2명, 전신, 붙어 서 있음. 가로 사진, 사람 키가 화면 높이의 약 80%. 왼쪽: 팔 내림, 웃음. 오른쪽: 팔 내림(한 손은 허리 근처), 표정 잘 안 보임. 둘 다 손동작 없음. 호숫가, 실외. |
| pub_cp0OklPokzs.jpg | 여러 명 | test | Patrick Hendry | https://unsplash.com/photos/cp0OklPokzs | 남자 2명, 정면, 전신, 붙어 서 있음. 왼쪽 사람: 왼손 브이(허리 높이, 옆으로 눕힘), 오른손 내림(없음), 옅은 웃음. 오른쪽 사람: 왼손은 엄지·검지를 편 손가락 총 모양으로 옆을 가리킴(브이 아님), 오른팔은 친구 어깨에 두름, 웃음. 모래밭, 실외. |
| pub_y9sCfjmnnaM.jpg | 여러 명 | test | Aryan Editz | https://unsplash.com/photos/y9sCfjmnnaM | 남자 3명, 정면, 전신, 어깨를 붙이고 나란히 서 있음. 왼쪽: 한 손은 주머니, 다른 손은 내려서 물건(휴대폰으로 보임)을 듦. 가운데: 양손 주머니·허리 근처. 오른쪽: 양손 주머니에 걸침. 셋 다 손동작 없음, 안 웃음. 숲길, 실외. |
| pub_1wTOyGYdv_g.jpg | 사람 없음 | tune | Lisa Anna | https://unsplash.com/photos/1wTOyGYdv_g | 사람 없음. 가구 없는 빈 방, 나무 바닥이 넓게 보임, 큰 창과 발코니 문. 실내. |
| pub_f3G3lPqxrfQ.jpg | 사람 없음 | tune | Aleksandr Zaitsev | https://unsplash.com/photos/f3G3lPqxrfQ | 사람 없음. 방 구석의 노란 안락의자 1개와 스탠드 조명, 나무 바닥, 벽에 햇빛·그림자. 실내. |
| pub_77JACslA8G0.jpg | 사람 없음 | tune | Katja Rooke | https://unsplash.com/photos/77JACslA8G0 | 사람 없음. 거실: 회녹색 소파, 나무 탁자, 푸프, 러그, 화분. 바닥은 러그와 나무 바닥 일부. 실내. |
| pub_OBP_KLYsXbc.jpg | 사람 없음 | test | Elliott Blair | https://unsplash.com/photos/OBP_KLYsXbc | 사람 없음. 공원의 나무 벤치 1개(정면), 낙엽 깔린 땅, 뒤로 잔디밭과 나무. 실외. |
| pub_Ct_Fneq-wLY.jpg | 사람 없음 | test | Ricardo Resende | https://unsplash.com/photos/Ct_Fneq-wLY | 사람 없음. 빈 모래사장과 파도, 멀리 방파제, 모래에 발자국. 실외. |
| pub_ThZwoUcVQM4.jpg | 헷갈리는 손 | tune | ola szkolda | https://unsplash.com/photos/ThZwoUcVQM4 | 여자 1명, 정면, 전신, 서 있음. 양팔을 몸 옆으로 내림(양손 없음). 안 웃음. 흑백 사진, 사람 키가 화면 높이의 약 55%. 스튜디오(실내). |
| pub_AGRHlcm02I8.jpg | 헷갈리는 손 | tune | GRAHAM MANSFIELD | https://unsplash.com/photos/AGRHlcm02I8 | 남자 1명, 몸은 정면·얼굴은 옆, 전신, 걷는 중. 오른손에 종이컵을 가슴 높이로 듦, 왼손은 목에 건 카메라를 잡음. 안 웃음. 주차장 옥상, 실외. |
| pub_2PEw9KDDlzM.jpg | 헷갈리는 손 | tune | Bryan Castrillon | https://unsplash.com/photos/2PEw9KDDlzM | 여자 1명, 정면(고개는 아래·옆), 전신, 맨발로 서서 조리대에 기댐. 오른손에 머그컵을 어깨 높이로 듦, 왼손은 조리대 위(없음). 안 웃음. 부엌(실내). 조리대 옆면에 다리가 비침. |
| pub_5FNGXM_-g88.jpg | 헷갈리는 손 | tune | Mohamed Benziane | https://unsplash.com/photos/5FNGXM_-g88 | 남자 1명, 정면, 전신, 서 있음. 두 손을 배 아래에서 모아 잡음(양손 없음). 안 웃음. 정장. 뒤쪽 멀리 작은 행인이 보임. 실외 회랑. |
| pub_8T51V8xri94.jpg | 헷갈리는 손 | test | Dean Tyler | https://unsplash.com/photos/8T51V8xri94 | 남자 1명, 정면, 전신, 서 있음. 두 손을 가슴 앞에서 맞잡음(한 손 주먹을 다른 손으로 감쌈, 양손 없음). 웃음. 바닷가, 실외. |
