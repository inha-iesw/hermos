# WP7 장치 전제 조사 probe

WP2, WP4, WP6 설계가 기대는 전제 3건(구현 명세의 INV-01 ~ INV-03)을 장치에서 확인하는 probe와 시험임.

- 조사 대상: CUDA driver와 HERM0S kernel module의 동작. 제품 코드는 바꾸지 않음
- 기준 장치: Jetson Thor, kernel 6.8.12-1021-tegra, driver 595.78, CUDA 13.2
- `test/test_premises.py`가 probe를 실행하고 관측값을 JSON으로 남김. 판정 규칙은 `test/judgement.py`에 있으며 기준 장치에서 기록한 동작임. 다른 장치나 driver에서 실패하면 전제를 그 장치에서 다시 판정해야 함
- `test/test_judgement.py`는 판정 규칙을 장치 없이 시험함. 정상 기록 1건과 한 가지만 틀린 기록들을 넣어 각 규칙이 거부하는지 확인함

## 전제 3건과 probe

| 전제 | 확인할 내용 | probe |
|---|---|---|
| U-1 (INV-01) | consumer가 import한 GPU 메모리를 만든 프로세스가 종료한 뒤에도 쓸 수 있는지 여부 | `wp7_memory_probe owner`, `importer` |
| U-2 (INV-02) | 종료 통지 시점에 종료한 프로세스의 GPU 작업이 멈추고 context가 정리되었는지 여부 | `wp7_exit_observer`, `wp7_exit_victim` |
| U-3 (INV-03) | 물리 메모리가 확보되는 호출과 할당 단위 | `wp7_memory_probe stages` |

## probe별 관측 방법

### wp7_memory_probe: CUDA driver API만 사용

- `owner`: GPU core가 pool 블록에 쓰는 종류의 할당(pinned device memory)을 만들어 값을 채우고 내보냄. descriptor는 SCM_RIGHTS로 보냄
- `importer`: descriptor를 import하고 닫은 뒤 map함. 요청에 따라 내용 대조, 새 값 쓰기, 해제를 수행함
- 시험은 owner를 3가지 방식(순서대로 해제, `_exit`, SIGKILL)으로 끝내고 종료 전후의 importer 쪽 내용과 `MemAvailable`을 비교함
- `stages`: 메모리 호출마다 `MemAvailable`을 기록함
- `hold`: 표준 입력이 닫힐 때까지 context를 유지함. 용도는 아래 한계 항목에 있음

### wp7_exit_observer와 wp7_exit_victim: 종료 통지 전후의 GPU 쓰기 검출

- victim: HERM0S 구독자임. observer의 할당을 import하고 GPU kernel 1개를 실행함. kernel은 공유 영역을 약 20 s 동안 계속 덮어씀
- observer: 공유 영역을 표식 값으로 채우고 표본을 반복해 읽음. 표식 값이 아닌 word는 표식을 채운 뒤에 victim의 GPU 작업이 쓴 값임
  - 쓰기를 검출한 표본 뒤에는 표식을 다시 채움. 마지막으로 표식을 채운 시각부터 마지막 표본까지는 쓰기가 없었다는 뜻임
  - 표식을 채운 뒤 `cuCtxSynchronize()`로 반영을 기다림. `cuMemsetD32`는 채우기가 끝나기 전에 반환할 수 있음
  - 표본 읽기는 관측 구간의 끝이나 그 뒤에 읽은 표본으로 끝남. observer가 한동안 실행되지 못해도 구간 전체가 관측됨
- 방식 3가지
  - `kmod`: victim을 SIGKILL하고 kernel module이 victim의 구독을 지울 때까지 기다린 뒤 200 ms 동안 관측함. module은 종료한 프로세스의 메시지 참조도 같은 잠금 구간에서 지우므로 참조 기반 회수가 보게 되는 시점과 같음
  - `waitpid`: victim을 SIGKILL한 직후부터 관측을 시작해 부모의 `waitid()`가 종료를 처음 보고한 시각의 200 ms 뒤까지 관측함. 보고 시각의 앞과 뒤가 끊김 없이 한 구간에 들어감
  - `control`: victim을 관측 구간 동안 살려 둠. 살아 있는 프로세스의 쓰기를 표본 읽기가 검출하는지 확인하는 대조 조건임
- 출력의 `reaped_after_kill_us`는 `waitid(WNOWAIT)`가 종료를 처음 보고한 시각임. victim의 실제 회수(`waitpid()`)는 관측이 끝난 뒤에 수행함
- 시행마다 victim의 GPU context를 붙잡을 수 있는 프로세스를 조사함. 대상은 victim의 자식과 victim과 이름이 같은 프로세스(앞선 victim이 fork한 HERM0S unlink daemon)임. 대상별 pid, 시작 시각, NVIDIA descriptor 수를 기록하고 대상의 descriptor를 끝까지 읽지 못한 시행은 무효로 판정함
- victim에는 `LD_PRELOAD`를 1개만 전달함. 호출한 셸의 `LD_PRELOAD`는 넘기지 않음

## 한계 3건

- 메모리 관측 수단은 `MemAvailable` 하나임. Thor는 CPU와 GPU가 메모리를 함께 쓰고 `nvidia-smi`는 Thor에서 메모리 사용량을 보고하지 않음. GPU가 runtime suspend 상태이면 active 상태보다 `MemAvailable`이 약 500 MiB 낮게 읽힘. 그래서 시험은 값을 비교하는 동안 `hold`로 CUDA context를 유지함
- INV-02는 kernel 형태 1가지(256 thread 블록 1개가 16 KiB에 쓰기)와 시행당 victim 1개로 측정함. 통지 뒤에 쓰기가 이어질 수 있는지를 보여 주며 종료한 프로세스의 GPU 작업이 지속되는 시간의 상한은 정하지 못함
- observer가 victim을 끝내지 못하고 죽으면 victim의 kernel이 GPU를 최대 약 20 s 점유함

## 빌드와 실행

`hermoslib`을 제공하는 설치와 session runner용 device bundle이 필요함. 둘은 같은 소스에서 만든 것이어야 함.

```bash
source /opt/ros/humble/setup.bash
source install/hermos/<stage>/local_setup.bash
colcon build --base-paths experiments/wp7 --packages-select wp7_device_premises \
  --build-base build/hermos/<wp7-stage> --install-base install/hermos/<wp7-stage> \
  --cmake-args -DBUILD_TESTING=ON -DCMAKE_BUILD_TYPE=Release \
    -DCUDAToolkit_ROOT=/usr/local/cuda-13.2 \
    -DCMAKE_CUDA_COMPILER=/usr/local/cuda-13.2/bin/nvcc -DCMAKE_CUDA_ARCHITECTURES=110
RCLPY_HERMOS_DEVICE_BUNDLE="$PWD/build/hermos/<wp7-stage>/<bundle>" \
  python3 -B phase4_gpu_core_probe/repair/session/run_device.py \
  "$PWD/log/hermos/ecosystem/<new-stage>" env WP7_RUN_DEVICE=1 \
  ctest --test-dir build/hermos/<wp7-stage>/wp7_device_premises \
  -R '^test_device_premises$' --no-tests=error --output-on-failure
```

- architecture 110은 Thor GPU의 값임
- `WP7_RUN_DEVICE=1`이 없으면 장치 시험은 skip됨
- 판정 규칙의 host 시험은 장치 없이 실행함: `ctest --test-dir build/hermos/<wp7-stage>/wp7_device_premises -R '^test_judgement$'`
- 시험별 관측값은 `<new-stage>/peers/wp7/` 아래에 JSON으로 남음
