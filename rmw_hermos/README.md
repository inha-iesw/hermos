# rmw_hermos · WP8

ROS 2 Humble에서 일반 `rclpy`와 `rclcpp` 앱이 선택할 수 있는 **DDS 전용 RMW 시제품**이다.
같은 호스트의 모든 표준 토픽과 제어 기능을 Fast DDS로 처리한다.
기존 HERM0S CPU·GPU 어댑터와 별도로 설치하며, 이 경로에는 HERM0S 커널 모듈, 공유 힙, heaphook, CUDA가 필요 없다.

`RMW_IMPLEMENTATION=rmw_hermos`만으로 Python 객체 변환이나 DDS 직렬화가 사라지지 않는다.
기존 CPU 공유 힙을 쓰려면 현재의 명시적 대여 API를 계속 사용한다.
같은 소유권과 반납 규칙을 새 RMW에 연결하는 작업은 WP9에 속한다.

## 설치 및 확인

검증한 환경은 Ubuntu 22.04 aarch64, ROS 2 Humble, `rmw` 6.1.4,
`rmw_implementation` 2.8.5, `rmw_fastrtps_cpp`와 `rmw_fastrtps_shared_cpp` 6.2.11,
Fast DDS 2.6.12, `rclpy` 3.3.22, `rclcpp` 16.0.21이다.
[패키지 의존성](package.xml)을 설치한 환경에서 워크스페이스 루트를 기준으로 실행한다.
테스트에는 Linux의 `/proc`, `nm`, `readelf`, GTest, pytest와 `tf2_msgs`가 필요하다.

```bash
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH PYTHONPATH LD_LIBRARY_PATH
unset LD_PRELOAD RMW_IMPLEMENTATION
source /opt/ros/humble/setup.bash
colcon --log-base log/hermos/wp8/build build --base-paths rmw_hermos \
  --build-base build/hermos/wp8 --install-base install/hermos/wp8 \
  --cmake-args -DCMAKE_BUILD_TYPE=RelWithDebInfo -DBUILD_TESTING=ON
source install/hermos/wp8/local_setup.bash
ctest --test-dir build/hermos/wp8/rmw_hermos --output-on-failure --no-tests=error
```

앱을 시작할 때 프로세스별로 구현을 선택한다.
아래 예제는 두 프로세스에서 각각 `rmw_hermos`, `rmw_fastrtps_cpp`를 출력한다.
실행 중인 프로세스의 RMW는 바뀌지 않는다.

```bash
for implementation in rmw_hermos rmw_fastrtps_cpp
do
  RMW_IMPLEMENTATION="$implementation" ROS_LOCALHOST_ONLY=1 python3 - <<'PY'
import rclpy
from rclpy.utilities import get_rmw_implementation_identifier
rclpy.init()
try:
    print(get_rmw_implementation_identifier())
finally:
    rclpy.shutdown()
PY
done
```

기존 앱으로 복귀할 때는 실행 중인 노드와 컨텍스트를 정리한 뒤 새 프로세스에서
`RMW_IMPLEMENTATION=rmw_fastrtps_cpp`를 지정한다. 영구 설정이나 ROS 데몬 변경은 필요 없다.

## 호출 경계와 수명

- [DDS 연결부](src/dds/fastdds/backend.cpp)는 Fast DDS 공통 C++ 함수를 사용한다.
  구체적인 타입 등록과 노드 생성·파괴, 내용 필터 변경, 직렬화 등은
  `RTLD_LOCAL`로 연 `librmw_fastrtps_cpp.so`의 핸들에서 함수 주소를 찾는다.
  RMW 선택기에 다시 연결하거나 프로세스 환경을 바꾸지 않는다.
- [컨텍스트](src/context/context.cpp)가 초기화 옵션을 복사하고 소유한다.
  Fast DDS의 `rmw_init`과 `rmw_context_fini`는 같은 이름의 전역 옵션 함수를 호출할 수 있어
  사용하지 않는다. 내부 컨텍스트가 문자열을 빌리며 첫 노드가 참가자를 생성하고
  마지막 노드가 해제한다. 노드가 남아 있으면 최종 해제를 거부한다.
  노드에 속하지 않은 가드 조건과 대기 집합은 컨텍스트보다 늦게 해제해도 된다.
  다만 최종 해제한 컨텍스트의 가드 조건은 더 기다릴 수 없다.
- [노드](src/context/node.cpp)와 [엔드포인트](src/endpoint/endpoint.hpp)는
  외부 핸들과 원래 식별자를 유지하는 DDS 핸들을 짝지어 관리한다.
  수신 정보와 발행자 GID는 외부 식별자로 돌려준다.
  이벤트는 엔드포인트를, 그래프 가드 조건은 노드의 자원을 빌린다.
- [대기 집합](src/wait/wait.cpp)은 프로세스 전체의 등록 목록에서 조건의 유효성과 종류를 확인하고
  별도 배열에서 DDS 대기를 수행한다. 대기 중에는 등록 목록의 잠금을 잡지 않는다.
  반환 시 준비된 항목의 원래 포인터를 보존하고 나머지만 비운다.
  Humble의 `rmw_wait()` 계약은 모든 항목이 대기 집합과 같은 컨텍스트에 속한다고 전제한다.
  이 구현은 Fast DDS와 호환되도록 **같은 프로세스에 있는 다른 컨텍스트의 항목도 허용한다.**
  이는 표준이 보장하지 않는 확장이며 도메인 격리와 메시지 전달 경로는 바꾸지 않는다.

[Humble 함수 대응표](doc/humble-rmw-api.csv)는 설치 경로의
`share/rmw_hermos/doc/`에도 들어간다. `source`와 `test` 경로는 각각
`src/`와 `test/` 기준이다. `shared`는 공통 C++ 함수, `backend`는 지정한 라이브러리에서
찾은 함수, `hermos`는 이 패키지에서 직접 처리하는 동작이다.
`rmw_ret_t`로 표기한 항목은 유효성 검사 또는 DDS가 반환한 오류 코드를 전달한다.

| 분류 | 함수 수 | 이 환경에서 확인한 동작 |
|---|---:|---|
| supported | 77 | 공개 진입점을 호출했다. 모든 인자와 QoS 조합을 시험한 것은 아니다. |
| profile | 6 | DDS 대여 가능 여부를 그대로 보고한다. 기본 프로필의 발행·수신 대여는 `RMW_RET_UNSUPPORTED`다. |
| unsupported | 5 | 발행·구독용 사전 할당 초기화와 정리 4개, 직렬화 크기 조회 1개가 `RMW_RET_UNSUPPORTED`를 반환한다. 직렬화와 역직렬화는 동작한다. |

두 Fast DDS RMW 패키지의 버전을 빌드 시 고정하고, 초기화 시 실제로 로드한 라이브러리 옆의
패키지 이름과 버전을 대조한다. 같은 버전으로 재포장한 바이너리의 ABI까지 판별하지는 못한다.
버전을 올릴 때는 컨텍스트 구조, 타입 등록, 공개 심벌과 내부 호출을 다시 대조해야 한다.
참조한 [Fast DDS RMW 6.2.11](https://github.com/ros2/rmw_fastrtps/tree/6.2.11)은
Apache-2.0으로 배포된다. 특히 [초기화](https://github.com/ros2/rmw_fastrtps/blob/6.2.11/rmw_fastrtps_cpp/src/rmw_init.cpp)와
[노드 수명](https://github.com/ros2/rmw_fastrtps/blob/6.2.11/rmw_fastrtps_cpp/src/rmw_node.cpp)에 의존한다.

## 검증 범위

| 시험 | 자동 검사 |
|---|---|
| V-20 | [설치·선택](test/loader/test_install.py)에서 Python과 C++의 미설치 실패, 선택과 복귀, 실제 로드 경로, C·C++ 타입 지원, 88개 심벌, 두 패키지의 버전 불일치 거부를 확인한다. |
| V-21 | [언어 간 시험](test/integration/test_interop.py)이 Python과 C++ 양쪽에서 두 RMW를 독립적으로 선택한다. 별도 프로세스 사이에서 UInt64, String, Image, 직렬화한 String의 순서와 내용을 양방향으로 비교한다. [직접 시험](test/endpoint/test_message.cpp)은 GID, 원본 수명, 오류 코드와 대여 상태를 확인한다. |
| V-22 | 그래프, 이름 변경, 도메인 격리, QoS 이벤트, 서비스, 파라미터와 액션의 성공·피드백·취소·결과를 시험한다. [컨텍스트](test/context/test_session.cpp), [대기](test/wait/test_wait.cpp), [종료](test/integration/test_shutdown.py) 시험은 다른 구현의 옵션과 잘못된 핸들 거부, 종료와 재초기화를 확인한다. |

2026-12-24에 Fast DDS RMW 6.2.10에서 V-20~22의 CTest 4개가 통과했다.
내부 pytest 31건은 설치 5건, 직접 호출 2건, 통합 24건이다.
직접 호출 시험은 선택기를 링크하지 않은 C++ 프로그램 두 개를 실행하며
Fast DDS 15건과 rmw_hermos 21건을 검사했다. 두 프로그램은 ASan·UBSan 빌드에서도 통과했다.
별도 GCC 커버리지 빌드에서 88개 함수 모두 한 번 이상 호출됐고,
직접 호출·통합 시험의 파일 열기 추적에서 HERM0S 및 GPU 장치 접근은 0건이었다.
`BUILD_TESTING=OFF`인 Release 설치에서도 Python String 송수신과 종료를 확인했다.
2027-01-02에는 Fast DDS RMW 6.2.11로 새로 빌드해 같은 CTest 4개와 내부 pytest 31건을 통과했다.

`bash scripts/verify`가 별도 검증용 설치에서 위 기능 시험과 기존 회귀 시험을 실행한다.
메모리 검사, 커버리지, 파일 열기 추적과 교대 측정은 별도로 실행했다.
이 워크스페이스의 기록은 `log/hermos/wp8/`에 있으며 원자료는 Git에 포함하지 않는다.
[교대 측정 절차와 결과](../experiments/g5/rmw_interop/README.md)는 같은 호스트의 DDS 경로에 한정한다.
다른 ROS 배포판, 원격 호스트, Cyclone DDS, HERM0S 공유 힙과 CUDA IPC 경로는 이 시험 범위에 포함되지 않는다.
