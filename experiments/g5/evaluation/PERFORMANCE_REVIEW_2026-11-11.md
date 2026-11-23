# rclpy HERM0S 성능 분석과 경쟁 구현 비교

후속 실험: [PyNITROS 직접 비교 및 import-cache A/B](../pynitros_comparison/README.md).
2026-11-12 KST의 cache 실행은 36조건·48,600건 무손실이며 HERM0S가 평균 12/18쌍,
p99 4/18쌍에서 더 빨랐다. 아래 내용은 이 후속 실행 이전의 분석으로 보존한다.

분석일: 2026-11-11 KST. 대상은 현재 작업 트리와 보존된 G5 원시 측정 자료다.
이번 작업은 코드 읽기, 원시 자료 재집계, 공식 upstream 조사이며 새 장치 benchmark는 실행하지 않았다.

**판정: payload zero-copy의 이점은 확인되지만, 일반적인 latency 우위는 아직 입증되지 않았다.**
큰 payload를 여러 프로세스가 사용하는 경우 복사·직렬화 제거의 가치가 크다.
반면 작은 메시지와 GPU descriptor에서는 Python/native 변환, worker·executor 전환,
수신마다 반복하는 CUDA import/map이 중요한 비용 후보다.
우선순위는 native metadata 일괄 처리, GPU import 재사용 설계, CPU wakeup 경로 단축이다.
정확한 개선율은 새 A/B 없이는 제시할 수 없다.

현재 outer HEAD는 `93524d2ca1db9a2e215006fd9955d5dc29833555`, backend HEAD는
`631a27917686fabf28a9e9d3b178f47a02553a3c`이며 두 저장소에 미커밋 변경이 있다.
2026-11-07 finalize PASS 기록은 존재하지만 현재 dirty 파일 목록은 그때 final identity보다 넓다.
이 보고서는 그 PASS를 현재 전체 diff에 재인증하지 않는다. 과거 성능 수치를 현재 설치본의
새 측정치로 간주해서도 안 된다. 특히 초기 로그의 `agnocast`는 당시 로컬 adapter 이름이며,
이번에 조사한 최신 upstream Agnocast의 실행 결과가 아니다.

**1. 실측 자료가 말하는 성능**

이번 [재집계 보고서](../../../log/hermos/g5/performance-review-20261111/reanalysis/report.md)는
CPU 40조건과 GPU 60조건의 원시 timestamps·teardown을 다시 읽었다.
fanout 18조건도 원시 publisher/subscriber 자료에서 재계산했다.
[집계 JSON](../../../log/hermos/g5/performance-review-20261111/metrics.json)과
[재집계 입력 해시](../../../log/hermos/g5/performance-review-20261111/reanalysis/evaluation.json)에
근거를 보존했다. 아래 GPU 중앙값은 run별 통계의 중앙값이며 전체 메시지를 합친 quantile이 아니다.

| 비교와 조건 | 확인된 결과 | 해석 |
|---|---|---|
| 초기 CPU, 1 KiB–4 MiB, fixed/dynamic, 두 RMW, 100 Hz, 각 1,000건 | 로컬 shared-heap 20,000/20,000, DDS 19,467/20,000. 무손실 12쌍 중 fill→consumer 평균 우세 2쌍, p99 우세 1쌍 | publish→callback만 보면 8쌍에서 평균 우세지만 borrow/fill을 포함하면 결론이 달라짐. CPU 소비 작업은 payload 양끝 검사 |
| 최적화 후 GPU strict, 1 KiB–4 MiB, 두 RMW, 50 Hz, 3회 반복 | 양쪽 합계 60,000/60,000. HERM0S publish 평균 중앙값 **0.346 ms**, fill→GPU-done 평균 **2.502 ms**, p99 **4.133 ms** | 양쪽 모두 같은 CUDA IPC payload core. HERM0S descriptor와 DDS descriptor 경로를 비교 |
| 위 GPU 30 matched pairs | HERM0S 완료 평균 우세 10/30, p99 우세 11/30. HERM0S/DDS 비율 중앙값 **1.172 / 1.178** | 평균·tail 모두 일관된 우위 없음. NITROS/PyNITROS와 직접 비교한 결과도 아님 |
| GPU payload 경로, 64 KiB, 8구독자, 5 Hz, 3회 반복 | 각 transport 7,200/7,200. HERM0S all-reader 평균 **6.583–7.710 ms**, DDS staging **9.054–9.075 ms** | 평균 **15.0–27.3% 감소**. p99 변화 −3.19%, +0.85%, −7.02%로 매번 개선되지는 않음 |
| GPU payload 경로, 4K RGB 24,883,200 bytes, 8구독자, 5/30 Hz | HERM0S **14,400/14,400**, DDS staging **7,452/14,400**. HERM0S 30 Hz all-reader 평균 **17.388–17.433 ms**, p99 **18.544–18.919 ms** | 전달 완전성 차이는 유효한 관측. DDS 손실 때문에 6쌍 모두 latency speedup 판정은 무효 |

GPU payload 비교의 DDS 경로는 pageable D2H→DDS→H2D이고, strict 비교는 양쪽 모두 CUDA IPC다.
두 실험의 속도 비율은 서로 다른 질문에 답한다. 손실된 메시지의 latency를 0으로 넣거나
살아남은 DDS 메시지만으로 speedup을 주장하면 안 된다. 50/100 Hz는 제공 부하이며 최대 처리량이 아니다.
이 결과는 Thor/Humble 계열의 합성 workload이며 현재 전체 diff, Orin, 실사용 VLN의 수용 결과가 아니다.

기존 P1/P2는 scalar worker 왕복과 byte별 metadata 접근을 줄였다.
과거 전후 비교에서 publish 평균의 run 중앙값은 3.617→0.357 ms, voluntary context switches는
289.632→14.448/관측행으로 감소했다. 다만 after run의 전체 identity gate는 실패했고 후속
strict run이 별도로 통과했다. 시간순 두 phase의 clock/thermal drift도 있으므로 전후 수치를
정밀한 인과 효과나 P1/P2 각각의 효과로 해석하지 않는다.
[기존 분석과 gate 한계](EVIDENCE.md).

**2. 현재 CPU 경로의 비용**

```mermaid
flowchart LR
  A[Python loan·resize] --> B[PublisherWorker]
  B --> C[공유 힙에 직접 fill]
  C --> D[worker publish·kernel ioctl]
  D --> E[구독자별 MQ 알림]
  E --> F[native epoll·RECEIVE·queue]
  F --> G[Python notifier·GuardCondition]
  G --> H[rclpy executor·callback]
  H --> I[마지막 alias 해제·kernel ref 반환]
```

| 구간 | 현재 코드에서 확인한 비용 | 개선 방향 |
|---|---|---|
| publisher 준비 | borrow/resize/publish별 mutex·condition-variable worker 왕복. 프로세스 전체 active CPU loan 1개 | borrow+필요 resize들을 한 worker command로 준비. 구조 변경의 allocation-thread 계약 유지 |
| native publish/receive | topic write lock, 매 호출 scratch allocation, 구독자 열거, 구독자별 userspace `mq_send` | upstream eventfd·notify-list 사전 계산·lock 범위 축소를 독립 검토 |
| Python dispatch | subscription별 notifier가 GIL을 얻어 guard trigger, 이후 rclpy executor가 task 실행 | native guard trigger 또는 runtime 단위 notifier, 제한된 synchronous callback batching을 각각 평가 |
| typed accessor | `_info()` dict/member tuple 생성, member lookup, child info 및 resolve 반복 | schema-level immutable metadata/member-index cache 또는 fused native accessor |
| receive owner | 여러 shared_ptr/lease/root wrapper 생성 | 측정 후 ownership이 같은 작은 객체만 통합 |
| CPU `.as_tensor()` | foreign read-only 검증에서 `/proc/self/maps` open/read/parse/close | mapping owner가 제공하는 identity·range·generation에 검증을 연결할 수 있는지 검토 |

근거: [publisher worker](../../../rclpy_zc/src/publisher_worker.cpp) 80–178행,
[root](../../../rclpy_zc/src/types/root.cpp) 130–242행,
[typed dispatch](../../../rclpy_zc/rclpy_hermos/subscription/typed.py) 50–106행,
[notifier](../../../rclpy_zc/rclpy_hermos/subscription/endpoint.py) 83–106행,
[accessor](../../../rclpy_zc/rclpy_hermos/types/message.py) 25–106행,
[kernel ioctl](../../../hermos/hermos_kmod/hermos_ioctl.c) 902–1100행,
[provenance](../../../rclpy_zc/src/subscriber/provenance.cpp) 86행 이후.

이미 있는 최적화와 비용 경계도 중요하다. scalar write는 caller thread에서 수행한다.
native receive는 최대 10 descriptors를 batch로 받고 queue notification도 coalescing한다.
CPU publisher mapping은 새 publisher 발견 때 하므로 메시지마다 mmap하지 않는다.
일반 `.buffer()`에는 CPU Tensor용 proc-maps scan이 없다. 현재 provenance 변경은 기존 scan의
`ifstream/sscanf`를 bounded read/`from_chars`/early return으로 개선한 것이므로 그 효과를 다시
미구현 개선안으로 세지 않는다. Waitable의 5 ms 값은 lost-wake 확인 조건이며 모든 메시지의 지연 하한이 아니다.

현재 `BUILD_TESTING` observation 경로는 receive/release마다 mutex 및 `gettid` syscall을 수행한다.
성능 측정은 동일한 Release/`BUILD_TESTING=OFF` artifact로 비교해야 한다.
[native observation](../../../rclpy_zc/src/subscriber/native.cpp) 44–66행.

대형 CPU payload에는 free 시 `MADV_REMOVE`와 재사용 시 page fault도 영향을 준다.
[reclaim 구현](../../../hermos/hermos_heaphook/src/reclaim.rs),
[외부 A/B의 근거와 한계](EXTERNAL_REVIEW.md)를 참고할 수 있다.
그러나 CPU reclaim/P3 변경과 추가 실험은 기존 사용자 요청에 따라 보류 상태로 유지한다.
이를 이번 실행 계획의 첫 최적화로 편입하지 않았다.

**3. 현재 GPU 경로의 비용**

producer는 미리 만든 shared GPU pool에 DLPack/Torch로 직접 쓰고 ready event를 기록한다.
descriptor만 CPU로 전송한다. consumer는 descriptor를 decode한 뒤 shared storage를 map하고
consumer stream에 producer-ready dependency를 넣는다. tensor alias와 GPU 작업 완료 이후 read reference를 반환한다.
전송 경로에서 payload memcpy가 없어도 descriptor 및 mapping 비용은 남는다.

기존 [8조건 cost diagnostic](../../../log/hermos/g5/gpu-costs-01/results/report.md)의 HERM0S 구간 평균은 다음과 같다.
이는 계측된 과거 실행이며 현재 전체 diff의 실측값이나 구간별 제거 가능 시간으로 간주하지 않는다.

| 구간 | 평균 범위 | 해석 |
|---|---:|---|
| GPU prepare | 18–22 µs | native prepare와 native descriptor→Python dict/list 변환 포함 |
| descriptor fill, resize 포함 | 222–252 µs | 이미 생성된 dict/list→typed owner 작성·검증·FFI 비용 |
| descriptor decode | 96–100 µs | typed owner→Python dict/list 변환 |
| native map wrapper | 445–498 µs | dict→native descriptor 변환·owner polling·locks·FD 획득·CUDA import/map/events·GIL 재획득 포함 |
| 4 MiB GPU completion wait, 두 transport | 885–1,004 µs | 남은 GPU 작업·checksum·스케줄링을 포함하며 순수 transport 시간이 아님 |

fill은 resize를 포함하고 tensor export는 decode/map을 포함한다. 이 중첩 구간과
publish→callback/완료 구간의 평균·percentile을 단순 합산하지 않는다.
계측 경계는 [cost peer](../gpu_latency/costs/peer.py) 61–73, 86–89, 113–118행에서 확인할 수 있다.

가장 큰 구조적 차이는 **현재 consumer가 idle import cache를 쓰지 않는다는 것**이다.
매 `as_tensor()`마다 metadata attach, UDS/SCM_RIGHTS FD 획득, CUDA VMM import/map/access,
ready-event import를 수행한다. 의도적인 strict lifetime 설계이므로 예전 cache를 그대로 되살려서는 안 된다.
[core patch](../../../phase4_gpu_core_probe/repair/patches/core-lifecycle.patch) 2571–2605행.

그 밖의 확인 사항:

- descriptor 생성/해석에 generic tree traversal과 Python 객체가 남아 있다.
  [metadata.py](../../../rclpy_hermos_gpu/rclpy_hermos_gpu/endpoint/metadata.py),
  [native dict conversion](../../../rclpy_hermos_gpu/src/runtime/bindings.cpp) 15–70행.
- wrapper는 borrow/map별 completion event를 만들고, read release에서는 wrapper와 core의
  completion 처리 계층이 겹친다. event 재사용·통합은 lease/alias 및 실패 시 quarantine 계약을 보존해야 한다.
  [runtime](../../../rclpy_hermos_gpu/src/runtime/runtime.cpp) 110–125, 212–266행,
  [core patch](../../../phase4_gpu_core_probe/repair/patches/core-lifecycle.patch) 3112행 이후.
- committed block에는 100 ms reuse grace가 있다. 따라서 이상적 steady-state rate 상한은
  `blocks / 0.1초`이며 4/8/16 blocks는 각각 40/80/160 publications/s다.
  reader hold와 GPU 작업 때문에 실제 상한은 더 낮을 수 있다. 메시지 지연에 100 ms를 더한다는 뜻은 아니다.
  [runtime 계약](../../../rclpy_hermos_gpu/README.md) 93행 이후.
- native borrow/map/prepare는 이미 GIL을 해제하고, FD import 동안 runtime mutex도 놓는다.
  producer ready는 block별 event를 재사용하며 정상 consumer는 stream wait를 쓴다.
  이를 새로 도입할 최적화처럼 제안하지 않는다.
- pool allocation은 O(blocks×payload), consumer가 payload 전체를 읽는 트래픽은 O(readers×payload)다.
  zero-copy는 연산·메모리 읽기 비용이나 모든 fanout 비용이 O(1)이라는 뜻이 아니다.

**4. 경쟁 구현에서 참고할 사항**

직접 같은 장치에서 세 프레임워크를 비교한 측정은 없다. 다음은 구현 비교이며 공개 FPS나
다른 장치의 µs 수치를 HERM0S의 속도 순위로 변환하지 않는다.

| 구현·분석 기준 | 공유 경로 | 참고 가치와 비교 한계 |
|---|---|---|
| Agnocast main `462908ee` | 동일 주소의 CPU shared heap, readonly subscriber mapping, C++ loan/IPC pointer | HERM0S CPU backend의 upstream. 최신 notification/locking delta가 직접적인 참고 대상. 공식 지원은 rclcpp이며 rclpy binding 비용을 포함하지 않음 |
| NITROS 4.0 개념 및 4.6 소스 | type adaptation/negotiation, GPU storage 유지, intra-process 전달; 버전·bridge에 따라 별도 IPC 경로 | 같은 프로세스의 GPU 파이프라인에 유리. HERM0S 별도 프로세스와 동등 조건으로 간주하면 안 됨 |
| PyNITROS v4.6-0 | publisher VMM pool→ROS bridge descriptor→consumer import cache | 매핑 재사용·block별 event 재사용 참고. 일반 Image/Tensor builder는 producer pointer→pool D2D copy |
| ROS 2 CUDA buffer backend `c0c9df3c` | `rosidl::Buffer`, CUDA VMM, FD 전달, scoped handles, imported mapping cache | 현재 가장 유사한 GPU 설계 참고. Lyrical/최신 upstream과 현재 Humble 포크 사이의 배포·API 차이가 있음 |

Agnocast는 `LD_PRELOAD` allocation interception과 loan 구간을 이용해 동적 vector/string도
직렬화 없이 공유한다. 로컬에도 이 기반과 local/kernel 이중 reference counting이 이미 있다.
[고정 upstream 설계](https://github.com/autowarefoundation/agnocast/blob/462908ee2af1bbe80e85f4836fc8113a53271a31/docs/shared_memory.md),
[공식 지원 범위](https://github.com/autowarefoundation/agnocast/blob/462908ee2af1bbe80e85f4836fc8113a53271a31/README.md).

실제로 선별 검토할 upstream 변경은 다음과 같다.

| upstream 변경 | 로컬에 적용할 아이디어 | 주의점 |
|---|---|---|
| [#1432 MQ→eventfd](https://github.com/autowarefoundation/agnocast/pull/1432) | `PUBLISH ioctl`에서 kernel이 직접 subscriber eventfd signal. userspace syscall을 1+N에서 1로 축소 | fanout signal 자체는 여전히 O(N). ioctl ABI·FD lifetime·namespace teardown 변경 |
| [#1504 notify-list 사전 계산](https://github.com/autowarefoundation/agnocast/pull/1504) | endpoint 등록/삭제 때 대상 갱신, publish의 allocation/hash traversal 감소 | topology 변화와 삭제 경합, domain/filter 정책 보존 |
| [#1674 topic lock 축소](https://github.com/autowarefoundation/agnocast/pull/1674) | allocation·lookup을 write lock 밖으로, 독립 subscriber receive는 reader lock | 단순 `down_write→down_read` 치환 금지. bitmap·mapping mutex·관측 counters·rollback 계약 검증 |
| [#1673 idle daemon lock](https://github.com/autowarefoundation/agnocast/pull/1673) | 변화 없는 background poll에서 global write lock 회피 | 실제 주기적 tail과 연결되는지 먼저 측정 |

#1432 개발자 측정의 publish p50은 약 46–50% 감소했지만 E2E의 의미 있는 개선은 확인하지
못했다고 명시한다. cell당 1 trial 등 조건이 달라 HERM0S E2E 50% 개선 예측으로 사용하지 않는다.
CIE의 callback-group별 thread/affinity 제어도 참고 가능하지만 Python GIL이나 rclpy handoff를
자동으로 해결하지 않는다. [CIE 문서](https://autowarefoundation.github.io/callback_isolated_executor_doc/latest/).

NITROS는 버전을 구분해야 한다. 4.0 문서의 zero-copy 조건은 같은 프로세스에 NITROS 노드를
배치하는 것이며, 4.5에는 GXF sunset 및 CUDA streaming 변화가 있었다. 따라서 모든 버전을
GXF 기반이라 부르면 부정확하다.
[4.0 개념 문서](https://nvidia-isaac-ros.github.io/v/release-4.0/concepts/nitros/index.html),
[공식 릴리스 기록](https://nvidia-isaac-ros.github.io/releases/index.html).
4.6은 외부 GPU storage를 wrap할 수 있지만 일반 ROS Image 변환에서는 D2H/H2D와 동기화가 발생한다.
[v4.6 Image 변환](https://github.com/NVIDIA-ISAAC-ROS/isaac_ros_nitros/blob/v4.6-0/isaac_ros_nitros_type/isaac_ros_nitros_image_type/src/nitros_image.cpp),
[Managed publisher](https://github.com/NVIDIA-ISAAC-ROS/isaac_ros_nitros/blob/v4.6-0/isaac_ros_managed_nitros/include/isaac_ros_managed_nitros/managed_nitros_publisher.hpp).

PyNITROS 4.6의 subscriber는 `(sender_pid, memblock_fd)`에 대해 GPU mapping을 저장하여 첫
수신 이후 FD 획득과 VMM import를 생략한다. 반면 Image/Tensor builder의 `cuMemcpyDtoDAsync`는
payload 복사다. CPU staging을 피한다는 주장과 producer부터 소비자까지 무복사라는 주장은 다르다.
[subscriber cache](https://github.com/NVIDIA-ISAAC-ROS/isaac_ros_nitros/blob/v4.6-0/isaac_ros_pynitros/isaac_ros_pynitros/isaac_ros_pynitros_subscriber.py),
[Image builder](https://github.com/NVIDIA-ISAAC-ROS/isaac_ros_nitros/blob/v4.6-0/isaac_ros_pynitros/isaac_ros_pynitros/pynitros_type_builders/pynitros_image_builder.py),
[Tensor builder](https://github.com/NVIDIA-ISAAC-ROS/isaac_ros_nitros/blob/v4.6-0/isaac_ros_pynitros/isaac_ros_pynitros/pynitros_type_builders/pynitros_tensor_list_builder.py).
callback 전 event synchronize, view 종료 시 stream synchronize, pool-full의 sleep 재시도는
HERM0S의 비동기 stream/alias 계약에 그대로 도입할 이점이 없다.
[view lifetime](https://github.com/NVIDIA-ISAAC-ROS/isaac_ros_nitros/blob/v4.6-0/isaac_ros_pynitros/isaac_ros_pynitros/pynitros_type_views/pynitros_type_view_base.py),
[pool builder](https://github.com/NVIDIA-ISAAC-ROS/isaac_ros_nitros/blob/v4.6-0/isaac_ros_pynitros/isaac_ros_pynitros/pynitros_type_builders/pynitros_type_builder_base.py).

현재 NVIDIA 공식 문서는 **2026-09-21 NITROS/PyNITROS deprecated 및 `rosidl::Buffer`+
CUDA backend 전환**을 명시한다. 신규 설계 참고는 이 후속 구현도 포함해야 한다.
[고정 README](https://github.com/NVIDIA-ISAAC-ROS/isaac_ros_nitros/blob/260cee67e8344db363f7584256ae161d03abfd01/README.md).
후속 구현의 핵심은 persistent mapping과 메시지별 UID/refcount를 분리하는 것이다.
SCM_RIGHTS FD dispatcher를 프로세스 단위로 공유하고 recycler가 GPU 완료 이후 자원을 회수한다.
[IPC manager](https://github.com/ros2/rosidl_buffer_backends/blob/c0c9df3c799d90e539adc901d22649b978c23b21/cuda_buffer_backend/cuda_buffer/src/cuda_buffer_ipc_manager.cpp),
[recycler](https://github.com/ros2/rosidl_buffer_backends/blob/c0c9df3c799d90e539adc901d22649b978c23b21/cuda_buffer_backend/cuda_buffer/src/cuda_buffer.cpp),
[stream handles](https://github.com/ros2/rosidl_buffer_backends/blob/c0c9df3c799d90e539adc901d22649b978c23b21/cuda_buffer_backend/cuda_buffer/include/cuda_buffer/cuda_buffer_handle.hpp).
Python scoped buffer API도 존재한다. direct output allocation은 최종 저장소에 생산하지만,
기존 pointer를 `to_buffer`로 가져오는 경로에는 D2D copy가 있다.
[Python API](https://github.com/ros2/rosidl_buffer_backends/blob/c0c9df3c799d90e539adc901d22649b978c23b21/cuda_buffer_backend/cuda_buffer_py/cuda_buffer/__init__.py).

후속 backend의 process-lifetime cache, FIFO recycler의 event blocking, 100 ms grace 및
free block이 없으면 성장하는 pool 정책도 tradeoff다. HERM0S는 bounded capacity와 teardown 계약을
유지하며 필요한 아이디어만 가져와야 한다.
[pool 구현](https://github.com/ros2/rosidl_buffer_backends/blob/c0c9df3c799d90e539adc901d22649b978c23b21/cuda_buffer_backend/cuda_buffer/src/cuda_memory_pool.cpp).

**5. 권장 개선 순서와 성공 조건**

| 순서 | 제안 | 근거·예상 범위 | 통과해야 할 조건 |
|---|---|---|---|
| A | 현재 Release 소스/설치본으로 baseline 고정, 구간별 진단 추가 | 과거 timings와 현재 diff 차이 해소 | 동일 clocks/affinity/QoS, 전체 수신, 시작/종료 identity 일치. 계측 run과 성능 run 분리 |
| B | GPU native metadata fill/decode + worker prepare 일괄 처리 | 과거 fill 222–252 µs, decode 96–100 µs 구간을 겨냥. 전부 제거 가능한 것은 아님 | scalar/type/size validation, schema ABI, generation, worker allocation, writable alias 금지 보존 |
| C | bounded GPU import cache를 별도 설계·평가 | 반복 map 445–498 µs 구간의 FD/VMM 비용 제거 가능성. 효과 잠재력 큼, 수명 변경 위험도 큼 | epoch+allocation+device+size identity, 메시지별 UID/refcount, in-flight pin, 상한·eviction·crash·restart·poison 검증 |
| D | CPU notifier→guard handoff 및 typed dispatch 비용 축소 | 작은 payload·많은 subscriptions에서 p99/CPU 개선 후보. 현재 절감량 미측정 | callback-group/async 계약, lost wake, 공정성, close race 유지. batching은 제한된 별도 정책 |
| E | Agnocast eventfd·notify-list·lock 개선 선별 이식 | syscall·allocation·fanout contention 감소 | 커널 ABI 및 bundle 갱신, namespace/endpoint teardown, concurrent receive와 관측 counters 검증 |
| F | metadata schema cache, GPU event 재사용·completion 계층 정리 | per-message allocation과 Python/driver 경계 비용 감소 | pointer-address만 캐시하지 않기, retained alias·stream dependency·failure quarantine 보존 |

B는 성능 근거가 있고 변경 범위를 metadata에 한정할 수 있어 첫 구현 실험으로 적합하다.
C는 절감 잠재력이 크지만 cache lifetime 설계가 먼저다. D/E는 CPU와 GPU descriptor 모두에 영향을
주므로 독립 variant로 분리해야 효과를 설명할 수 있다. CPU reclaim/P3는 이 순서에서 제외한다.

pool block 수는 단순 축소하거나 무제한 확장하지 않는다. 100 ms grace와 reader hold를 포함해
4/8/16/32 blocks에서 pool-full·메모리·실제 전달률을 같이 측정한다. 캐시와 pool 크기는 별개 변수다.

E4 DDS exporter도 별도 비용 경계다. 현재 native message를 **serialize한 다음** bounded queue에
넣고 timer가 output rate를 제한한다. 따라서 200 Hz 입력→30 Hz 출력이어도 serialize 비용이
30 Hz로 제한되는 것은 아니다. 실제 운영에서 이 비용이 크면 serialization 전 sampling/admission
정책을 검토할 가치가 있다. 이는 전달 의미를 바꾸므로 latency/손실 정책을 명시해야 한다.
raw native loan을 장기간 queue에 쌓는 대안은 pool 압박을 키울 수 있다.
[gateway](../../../hermos_runtime/src/dds_export/gateway.cpp) 20–48행,
[GenericSubscription](../../../hermos/src/hermoslib/include/hermos/hermos_subscription.hpp) 470–530행.

**6. 다음 측정에서 빠뜨리지 않을 항목**

1. 비교를 세 가지로 분리한다: CPU payload, 같은 GPU core의 descriptor transport,
   GPU 직접 생산 대 host staging. NITROS는 동일 프로세스/IPC를 별도 표기하고 PyNITROS의 D2D를 포함한다.
2. 현재 1 KiB–4 MiB baseline을 유지하고 별도로 1080p/4K, reader 1/2/4/8,
   offered rate sweep을 수행한다. 최대 처리량은 paced baseline에서 추정하지 않는다.
3. cold import와 warmed pool/cache, no-op/metadata-only/full-consume를 분리한다.
   GPU는 동일 consumer kernel을 써야 Python Torch와 custom C++ kernel 차이를 transport에 돌리지 않는다.
4. 최소 3회 독립 교대 반복으로 mean/p50/p99와 각 반복을 보고한다.
   p99.9는 충분한 표본 수를 확보한 별도 긴 실행에서만 논한다. 손실 조건은 survivor latency만으로 우승 판정하지 않는다.
5. CPU는 worker wait, syscall/message, voluntary/involuntary switches, minor/major faults,
   queue residence/drop, GIL 및 callback dispatch를 본다.
   GPU는 FD exchange/import hit/miss, map/unmap, event create/destroy/query,
   producer-ready→GPU-done→last-alias-release→block-reusable를 분리한다.
6. copied bytes(H2D/D2H/D2D)와 GPU kernel traffic을 구분하고 producer가 실제 최종 loan storage에
   출력할 수 있는지 확인한다. 이미 만든 tensor를 새 loan에 복사하면 application 경계의 copy가 남는다.
7. worst-reader·동일 ID all-reader 완료, drop/rejected map/pool-full, 실제 sender rate를 함께 본다.
   메모리는 PSS·tmpfs residency·allocation granularity를 포함하고 RSS나 imported GPU 사용량을 무작정 합산하지 않는다.
8. slow consumer·retained alias·producer 재시작·bounded shutdown·FD/VMA/event high-water를 검증한다.
   성능을 위해 read-only/UID/lifecycle 검사를 제거하는 것은 성공으로 인정하지 않는다.

이번 산출물은 이 분석 문서와 새 로그 디렉터리다. 제품 구현, stage/commit 등 Git 조작, kernel load,
reclaim 정책 변경 및 finalize 실행은 수행하지 않았다.
