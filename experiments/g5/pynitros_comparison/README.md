# HERM0S / PyNITROS 직접 비교

**2026-11-12 UTC: 발행 descriptor worker 5→1 배치**

`TensorPublisher.publish()`가 준비한 descriptor를 native plan으로 변환하고, 기존 worker의
한 명령에서 borrow·resize·fill·publish하도록 변경했다. worker 소유권, heaphook gate,
실제 allocation capacity 제한과 실패 시 취소 계약을 유지한다. Python proxy 처리 감소와
worker 왕복 감소가 함께 포함되므로 효과 전체를 CPU idle wake 비용으로 귀속하지 않는다.

기존 cache64 설치를 동결 소스/archive/artifact로 검증한 대조군으로 보존했다. 새 candidate는
`build|install/hermos/g5/pynitros-publisher-batch-01`의 Release/BUILD_TESTING=OFF copy install이다.
양쪽 core/cache patch와 PyNITROS bytes는 같으며, 새 source-bound bundle 하나에서 arm별로
별도 Python 환경을 선택한다. 현재 소스 검증을 완화하거나 이전 manifest를 덮어쓰지 않는다.

CPU 비고정, 30 Hz, 구독자 1명, 64 KiB·4 MiB, 64 warmup 뒤 **3,000건 × 3회 × 3 arm**을
실행했다. arm 순서는 baseline→candidate→Py, candidate→Py→baseline, Py→baseline→candidate로
순환했다. **54,000/54,000건 전달**과 정상 종료를 확인했다. 아래 ms 값은 실행별 통계의 중앙값이다.

| Payload | 발행 p50 기존→배치 | 전체 평균 배치 / Py | 전체 p99 배치 / Py | publish ≥1 ms 기존→배치 / 9,000건 |
|---|---:|---:|---:|---:|
| 64 KiB | 0.642→0.459 | 1.500 / 1.715 | 1.928 / 2.089 | 243→5 |
| 4 MiB | 0.626→0.436 | 2.205 / 2.467 | 2.514 / 2.807 | 107→11 |

발행 p50은 기존 대비 6/6쌍 감소했다. 전체 p99도 기존 대비 6/6쌍 감소했지만,
**publish ≥1 ms 0건 기준은 미달**이다(총 350→16 / 18,000건). Py 대비 평균은 6/6쌍 낮았고,
p99는 64 KiB 반복 2에서 2.398 vs 2.132 ms로 **0.266 ms 높았다**. 항상 우세하거나 최악 지연을
보장한다는 결론은 내리지 않는다. 발행 프로세스 voluntary switch는 메시지당 약 16.50→8.65회,
CPU 시간은 약 1.61→1.39 ms로 줄었다. 이는 process 전체 counter이며 함수 단독 비용이 아니다.

별도 300건·1회 계측에서 descriptor 경로 p50은 64 KiB 369.1→93.2 μs, 4 MiB 333.8→67.0 μs다.
기존 경로는 같은 메시지의 borrow + fill(내부 resize 포함) + publish 시간을 합한 뒤 분위수를
계산했다. candidate는 native plan 변환과 worker transaction을 포함한다. 추가 clock/proxy가
들어간 계측은 본 성능 결과에 섞지 않았다. 남은 candidate p50은 as_tensor 약 109–116 μs,
fill·alias 해제 약 102–122 μs, borrow 약 56–64 μs다. 이 구간별 p50을 더하지 않는다.

64 KiB 반복 2의 전체 지연 상위 30건에는 publish ≥1 ms가 없었다. 같은 ID 그룹의 평균 증가분 중
약 80.8%가 반환 이후 구간에 있었다. callback 진입 전과 callback→GPU 완료가 함께 늘었으나,
map·event 대기·GPU 연산을 더 나누지 않았으므로 notifier 또는 GPU 깨움 원인을 확정하지 않는다.
subscriber native guard 변경은 보류했다.

모든 arm에서 1초 주기로 CPU 주파수·cpuidle 누계·프로세스 CPU tick·GPU 주파수를 기록했고,
GPU utilization/process query는 각 실행 전후에 기록했다. 짧은 GPU 점유나 개별 메시지의 idle
transition을 추적한 자료는 아니다. GPU/CPU 클럭·스케줄러 정책은 변경하지 않았다.

검증은 중복 제외 host **2,084 PASS / 기존 4 FAIL / 170 SKIP**, 실제 generated GpuTensor를 쓰는
Python→Python uint8/float32 장치 시험 **2 PASS**다. 기존 TypeRegistryWriter 구현과 보안 테스트의
불일치 4건은 발행 배치 이전 baseline에도 존재했지만, 현재 전체 변경 세트의 writer/reader
경로·권한 계약 불일치로 자동 bridge discovery에 영향을 주는 제품 결함이다.
당시 **전체 host gate는 PASS가 아니다**. 기존 측정·검증 기록은 그대로 보존한다.
본 측정/별도 계측의 source archive 1,028개, 두 설치 artifact 508개, cache hit/miss, owner drain,
비고정 thread snapshot 및 runner/test/rmmod exit 0을 확인했다.

- [반복별·통합 비교](../../../log/hermos/g5/pynitros-publisher-batch-analysis-01/report.md)
- [구간별 별도 계측](../../../log/hermos/g5/pynitros-publisher-batch-analysis-01/costs.md)
- [원시 데이터·출처·종료 감사](../../../log/hermos/g5/pynitros-publisher-batch-full-01/validation.json)
- [host 검증과 기존 실패](../../../log/hermos/g5/publisher-batch-host-01/verification-summary.json)

```bash
export HERMOS_COMPARISON_VARIANT=publisher-batch
source experiments/g5/pynitros_comparison/environment.sh
export RCLPY_HERMOS_DEVICE_TIMEOUT_SECONDS=3600
python3 phase4_gpu_core_probe/repair/session/run_device.py \
  "$PWD/log/hermos/g5/pynitros-publisher-batch-new" \
  python3 -m experiments.g5.pynitros_comparison.publisher_batch.run \
  --output "$PWD/log/hermos/g5/pynitros-publisher-batch-new/results" \
  --sizes 65536 4194304 --samples 3000 --warmup 64 --repeats 3
```

별도 계측은 새 stage에서 `--samples 300 --repeats 1 --timing-diagnostics`를 사용한다.

**2026-11-12 KST: 구독자 CPU affinity 후속 A/B**

발행자 CPU 5를 고정한 채 구독자만 기존 `[0..13]` 또는 CPU 6으로 실행했다.
64 KiB·N1, 두 transport, 구독자 고정/비고정, 3반복의 **12조건·3,600건이 무손실**이었다.
두 번째 반복은 affinity·transport 실행 순서를 반전했다. 기존 cache 바이너리 254개는 동일하며
제품 코드, GPU 클럭, idle 설정 및 스케줄러 정책은 바꾸지 않았다.

HERM0S 구간 통계, **3회 합산 900건의 p50 / p90 / p99**, 단위 ms:

| 구간 | 구독자 비고정 | 구독자 CPU 6 |
|---|---:|---:|
| publish 반환→callback | 0.127 / 0.355 / 0.509 | 0.126 / 0.171 / 0.224 |
| callback→GPU 완료 | 0.746 / 0.794 / 0.861 | 0.749 / 0.786 / 0.879 |
| 전체 완료 | 1.491 / 1.668 / 1.831 | 1.475 / 1.539 / 1.749 |

반환→callback의 p90은 약 52%, p99는 약 56% 감소했다. 반복별로도 p99는 3/3 개선됐으나
p90은 2/3만 개선됐다. 구독자 placement가 이 구간의 분포를 좁힌다는 근거다.
notifier만 바꾼 실험은 아니므로 추가 Python hop 또는 CPU idle wake의 인과 기여를
분리하지는 못한다. CPU 5와 6은 서로 다른 코어이며 주파수 policy도 각각 CPU4·5와
CPU6·7로 나뉜다. 주파수·migration·cache locality 등의 변화도 함께 포함된다.

**알림 지연 감소가 GPU 재깨움 감소로 이어진다는 가설은 확인하지 못했다.**
callback→완료 p99는 줄지 않았고, 이번 비고정 대조군에서도 이전의 약 1.2 ms 꼬리가
재현되지 않았다. 이 구간은 host descriptor decode/map, Python 처리, GPU launch 및
completion wait를 포함하며 순수 GPU 실행 시간이 아니다. PyNITROS는 import/ready wait 후
callback에 진입하므로 각 구간의 의미가 HERM0S와 다르다.

전체 완료의 **3개 run 평균 / p99 중앙값**은 다음과 같다. 위 pooled quantile과 구별한다.

| 경로 | 구독자 비고정, ms | 구독자 CPU 6, ms |
|---|---:|---:|
| HERM0S | 1.531 / 1.799 | 1.500 / 1.746 |
| PyNITROS | 1.683 / 2.020 | 1.648 / 1.773 |

CPU 6 조건에서 HERM0S 평균은 같은 반복의 PyNITROS보다 3/3 낮았으나 p99는 **1/3만**
낮았다. 표시된 중앙값 차이만으로 안정적인 p99 우위를 주장하지 않는다. 이번 비고정
대조군에서도 HERM0S p99가 3/3 낮았으므로 구독자 고정으로 우열이 역전됐다고 읽지 않는다.

최악값도 별도로 남겼다. HERM0S 고정 repeat1 seq337은 전체 **5.892 ms** 중
반환→callback이 4.130 ms였고, 고정 repeat3 seq80은 전체 4.032 ms 중 publish 전이
2.828 ms였다. 비고정 전체 최댓값은 2.543 ms다. **p99 개선은 꼬리 완전 제거나 최악값
개선을 뜻하지 않는다.** 모든 원시 기록을 유지했으며 outlier를 제외하지 않았다.

native direct guard trigger는 notifier 깨움/GIL 획득을 줄이는 후보지만, 적용 시 현재
guard/context 수명, 진행 중 trigger와 close의 barrier, terminal error 알림,
waitable readiness latch 및 queued-root lost-wake 복구를 유지해야 한다. 5 ms lost-wake
검사는 독립 timer나 엄격한 복구 상한이 아니다. 이번에는 해당 제품 변경을 하지 않았다.

검증: host 142 tests PASS, 그중 시나리오 65개 CTest PASS. raw 구간·pooled·반복별 통계의
독립 재계산 차이 0 ns, source archive 1,008개 및 설치 artifact 254개 해시 일치,
thread snapshot 1,014행의 affinity 일치를 확인했다. HERM0S reader 6개 모두 cache
miss16/hit348/eviction0, 모든 peer 정상 종료 및 모듈 정상 unload를 확인했다.

- [구간별·반복별 분석](../../../log/hermos/g5/pynitros-subscriber-affinity-analysis-01/report.md)
- [원시 근거·동일 ID 꼬리·최댓값](../../../log/hermos/g5/pynitros-subscriber-affinity-analysis-01/analysis.json)
- [출처·affinity·종료 검증](../../../log/hermos/g5/pynitros-subscriber-affinity-full-01/validation.json)

재실행은 아래 발행자 affinity 명령과 같은 cache 환경·정식 runner를 사용하고 새 stage에서
다음 workload 옵션을 지정한다.

```text
--sizes 65536 --subscribers 1 --samples 300 --warmup 64 --repeats 3
--publisher-cpu 5 --subscriber-cpu 6 --compare-subscriber-unpinned
```

**2026-11-12 KST: 발행자 CPU affinity 후속 A/B**

cache 바이너리를 그대로 사용하고 두 경로의 발행 프로세스를 CPU 5에 고정했다.
같은 실행에서 비고정 대조군을 교차 배치했다. 64 KiB/4 MiB, N1, 두 transport,
고정/비고정, 3반복의 **24조건·7,200건이 모두 무손실**이었다.
GPU 클럭·스케줄러 정책·idle 설정 및 제품 코드는 변경하지 않았다.

| Payload | 경로 | publish p99 비고정→CPU 5, ms | ≥1 ms 건수 비고정→CPU 5 | 전체 p99 비고정→CPU 5, ms |
|---|---|---:|---:|---:|
| 64 KiB | HERM0S | 0.839 → 0.375 | 6 → 0 | 2.524 → 2.415 |
| 64 KiB | PyNITROS | 0.502 → 0.482 | 0 → 0 | 2.111 → 1.937 |
| 4 MiB | HERM0S | 0.609 → 0.450 | 5 → 0 | 2.700 → 2.599 |
| 4 MiB | PyNITROS | 0.513 → 0.490 | 0 → 0 | 2.828 → 2.771 |

publish p99와 건수는 **3회 합산 900개 메시지** 기준이다. 전체 p99 열은 **3개 run p99의
중앙값**이므로 서로 다른 집계이며 구간 quantile을 합산하지 않는다. HERM0S의 publish 평균과
p99는 같은 크기·반복의 고정/비고정 **6쌍 모두 고정 쪽이 낮았다**. 전체 p99는 4/6쌍만
줄었다. 이번 비고정 실행에서는 정확한 [1.0, 1.1) ms 구간의 메시지가 0건이었으므로,
이전 실행의 좁은 군집을 재현한 뒤 제거했다고 주장하지 않는다. ≥1 ms 꼬리 감소는 확인됐다.

발행자 affinity가 효과를 보였지만 **CPU idle wake만을 원인으로 확정할 수는 없다**.
caller/worker 외 CUDA·DDS 보조 스레드도 함께 고정되며 migration, cache locality,
스케줄링·주파수 동작도 달라진다. 시작/종료 snapshot에서 publisher의 모든 관측 스레드가
`[5]` 또는 기존 `[0..13]`, subscriber는 두 조건 모두 `[0..13]`임을 검증했다.
이는 측정 전 구간의 scheduler/idle trace는 아니다.

고정 이후에도 수신 측 꼬리가 남았다. 64 KiB 고정 repeat 3의 seq 350은 전체 3.415 ms 중
publish가 0.322 ms, 반환→GPU 완료가 2.764 ms였다. 같은 ID에서 확인한 값이다.
따라서 전체 p99 격차를 거의 전부 publish에 귀속시키는 결론은 유지할 수 없다.
publish 반환→callback 역시 반환 이전에 진행된 notification을 제외하므로 notifier 전체
비용의 엄격한 상한이 아니다.

코드 확인 결과 전송 descriptor는 이미 `TensorPublisher.publish()`에서 생성된다.
`borrow_tensor()`는 GPU block과 로컬 layout을 준비한다. 정상 publish의 worker 왕복은
root borrow 1회 + shape/strides/socket-path resize 3회 + publish 1회, **총 5회**다.
현재 endpoint callback·destruction의 worker-thread 계약을 보존하는 첫 최적화 후보는
이 작업들을 한 native worker 명령으로 합쳐 5→1회로 줄이는 것이다. 호출 스레드에서
0회로 처리하려면 endpoint serialization/close, TLS allocation gate, 실패 후 GPU publication
수명 계약을 함께 설계해야 한다. 이번에는 이 제품 변경을 구현하지 않았다.

taskset 자체에 heaphook를 preload하면 exec 전에 장치 등록이 생긴다. harness는 publisher의
preload를 wrapper 환경에서 제거하고 `taskset → env LD_PRELOAD=... → Python` 순으로
동일 PID를 유지하며 실제 peer에서만 초기화한다. affinity가 없는 기본 경로는 그대로다.
host 129 tests PASS, 이 중 시나리오 52개는 새 CTest 경로에서도 PASS했다.
설치 artifact 254개는 cache 실험과 동일하며 기존 결과 1,531개 파일의 해시를 보존했다.
장치 runner/test/rmmod exit 0, 정상 unload, 기존 host 자원 보존을 확인했다.

- [affinity 구간·반복별 보고서](../../../log/hermos/g5/pynitros-affinity-analysis-01/report.md)
- [같은 ID의 꼬리 분해와 원시 근거](../../../log/hermos/g5/pynitros-affinity-analysis-01/analysis.json)
- [실행·출처·종료 검증](../../../log/hermos/g5/pynitros-affinity-full-01/validation.json)

재실행은 기존 cache 환경에서 새 stage를 지정한다.

```bash
export HERMOS_COMPARISON_VARIANT=import-cache
source experiments/g5/pynitros_comparison/environment.sh
python3 phase4_gpu_core_probe/repair/session/run_device.py \
  "$PWD/log/hermos/g5/pynitros-affinity-new" \
  python3 -m experiments.g5.pynitros_comparison.run \
  --output "$PWD/log/hermos/g5/pynitros-affinity-new/results" \
  --sizes 65536 4194304 --subscribers 1 --repeats 3 \
  --publisher-cpu 5 --compare-unpinned
```

**2026-11-12 KST: import cache 후속 실험**

기존 strict 결과를 보존하고, 제공된 64-entry import-cache patch만 적용한 별도 core로
동일한 36조건을 실행했다. **cache HERM0S가 평균 12/18쌍, p99 4/18쌍에서 더 빨랐다.**
양쪽 각각 24,300/24,300건, 합계 48,600건을 손실 없이 받았다. 평균 지연의 경쟁력은 크게
개선됐으나 작은 payload의 p99 우위까지 확보한 것은 아니다.

| Payload | 구독자 | 이전 strict 평균 ms | Cache 평균 ms | 동시 PyNITROS 평균 ms | Cache/Py 차이 | Cache p99 ms | Py p99 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| 64 KiB | 1 | 2.676 | 1.572 | 1.705 | -7.8% | 2.819 | 2.026 |
| 64 KiB | 8 | 6.706 | 4.802 | 4.815 | -0.3% | 5.747 | 4.955 |
| 4 MiB | 1 | 3.039 | 2.343 | 2.431 | -3.6% | 3.549 | 2.644 |
| 4 MiB | 8 | 11.886 | 10.150 | 10.197 | -0.5% | 11.219 | 10.334 |
| 4K 상당 | 1 | 8.067 | 7.126 | 7.651 | -6.9% | 7.396 | 7.797 |
| 4K 상당 | 8 | 17.512 | 16.234 | 15.972 | +1.6% | 16.830 | 16.368 |

각 값은 실행 3회의 평균/p99 중앙값이다. 주 경계는 fill 시작부터 모든 reader의 GPU 완료까지다.
0.3–0.5% 차이를 유의한 우위로 해석하지 않는다. strict/cache는 서로 다른 시간대에 실행했으며,
GPU 클럭을 고정하지 않았다. 동시 PyNITROS 대조군의 repeat별 평균 변화 중앙값은
-0.009~-0.074 ms, HERM0S는 -0.633~-1.904 ms였다. cache가 큰 비용을 제거한다는 가설을
지지하지만, 이 시간대 간 비교가 각 내부 함수의 인과 기여를 분리하지는 않는다.

검증 및 해석:

- 모든 HERM0S reader 81개에서 miss 16회, hit 348회, eviction 0회를 확인했다.
  이는 warmup 64건을 포함한 총 364건이며, 측정 300건은 모두 cache hit였다.
  cache는 VMM import/map, ready event, metadata mapping을 함께 재사용한다.
- 제품 compilation input 차이는 `buffer_mapper.cpp` 하나와 추가 patch 파일뿐이다.
  PyNITROS 61개 artifact는 기존 측정본과 동일하다. 이전 결과·설치·core source 3,521개
  파일의 해시가 유지됐다. 새 provenance 시작/종료 일치, source archive 1,004개 및
  설치 artifact 254개 해시 일치, 원시 all-reader 평균/p99와 summary 차이 0 ns를 확인했다.
- 발행자 CPU의 N1→N8 증가분은 strict 0.46–0.60 ms/row에서 cache 0.32–0.37 ms/row로
  줄었지만 남았다. 따라서 fanout CPU 증가 전체를 FD 서비스 탓으로 돌릴 수 없다.
  voluntary context switch도 cache에서 16.5–16.7회/row로 PyNITROS 1.9–2.0회보다 많다.
- 64 KiB N1의 fill→publish 반환 p99는 cache 1.459 ms, PyNITROS 0.709 ms다.
  다음 후보는 발행자 worker 왕복 감소와 native descriptor 처리다. 이 후보의 효과는
  별도 계측/A/B로 확인해야 하며 notifier를 이번 측정만으로 원인에서 배제하지 않는다.
- 외부 구간 분해 표의 N8 구간 p50은 pooled reader, 전체 p50은 가장 늦은 reader 기준이었다.
  두 모집단을 혼합하거나 구간 p50을 더하면 안 된다. 새 분석은 동일 ID의 가장 늦은 reader와
  그 reader의 callback을 함께 선택하며, publish 반환 전 callback의 음수 간격도 보존한다.
- 정상 shutdown과 owner 0, 36개 group teardown 및 runner/test/rmmod exit 0을 확인했다.
  GPU reset이나 클럭 변경은 하지 않았다. 16/64 entry만 사용하는 이 실험은 eviction,
  장기 메모리 안정성, 실패 복구의 검증이 아니다.

이 patch는 **실험용이며 제품 core에 채택하지 않았다**. UID 검사와 정상 read 수명은 유지하지만,
제품 적용 전 cache hit의 allocation size 검증, allocation 실패 시 LRU/clear 처리,
cleanup 실패 뒤 quarantine 유지, 복수 mapper·동시 close를 보완·검증해야 한다.
원본 patch를 수정하지 않고 고정 유효 descriptor·mapper 하나·정상 종료 범위에서 측정했다.

- [strict/cache 비교와 구간·CPU 분석](../../../log/hermos/g5/pynitros-cache-comparison-01/report.md)
- [원시 근거 및 반복별 분석 JSON](../../../log/hermos/g5/pynitros-cache-comparison-01/analysis.json)
- [새 36조건 보고서](../../../log/hermos/g5/pynitros-cache-full-01/results/report.md)
- [cache·출처·종료 검증](../../../log/hermos/g5/pynitros-cache-full-01/validation.json)
- [기존 파일 보존 검증](../../../log/hermos/g5/pynitros-cache-audit-01/preservation-result.json)
- [실험 patch](import_cache/import-cache.patch), SHA256
  `f63bd3d3de0f017eb2b4988b6adddb7e52914e4eb6d05a81174b0a7abf810c52`

새 build/install은 `pynitros-cache-01`이며 CPU/core/GPU/kernel을 모두 새로 빌드했다.
관련 host 시험 117개 PASS, 그중 이 시나리오 40개는 기존 CTest target에서도 PASS했다.
기존 strict 설치가 준비된 workspace에서 cache 빌드는 다음과 같이 선택한다.

```bash
export HERMOS_COMPARISON_VARIANT=import-cache
bash experiments/g5/pynitros_comparison/build.sh
source experiments/g5/pynitros_comparison/environment.sh
# ROS2_CUDA_IPC_IMPORT_CACHE=64와 cache bundle을 선택한다.
# 아래의 정식 runner 명령에 새 output stage를 지정한다.
```

소스가 달라지거나 bundle이 이미 완성된 build 경로는 덮어쓰지 않는다.
기본 `HERMOS_COMPARISON_VARIANT=strict`는 기존 경로와 cache 비활성 설정을 유지한다.

**2026-11-11 KST: strict import 기준 비교**

2026-11-11 KST, Thor에서 현재 HERM0S 소스와 pinned PyNITROS 4.6 비교본을 실행했다.
**이번 30 Hz 합성 workload에서는 PyNITROS가 18개 비교쌍 모두에서 평균과 p99가 낮았다.**
양쪽 모두 측정 수신 24,300/24,300건, 총 48,600건을 전달했다.
이는 HERM0S 구현의 현재 지연 비용을 보여주며 최대 처리량이나 모든 응용의 우열을 뜻하지 않는다.

| Payload | 구독자 | PyNITROS 평균 ms | HERM0S 평균 ms | HERM0S 추가 지연 | PyNITROS p99 ms | HERM0S p99 ms |
|---|---:|---:|---:|---:|---:|---:|
| 64 KiB | 1 | 1.725 | 2.676 | +55.1% | 2.042 | 4.610 |
| 64 KiB | 8 | 4.823 | 6.706 | +39.0% | 4.939 | 9.015 |
| 4 MiB | 1 | 2.464 | 3.039 | +23.4% | 2.779 | 5.069 |
| 4 MiB | 8 | 10.229 | 11.886 | +16.2% | 10.381 | 14.634 |
| 4K 상당 24,883,200 bytes | 1 | 7.670 | 8.067 | +5.2% | 7.885 | 9.848 |
| 4K 상당 24,883,200 bytes | 8 | 16.045 | 17.512 | +9.1% | 16.560 | 19.015 |

각 값은 **독립 실행 3회의 통계 중앙값**이며 pooled-message quantile이 아니다.
추가 지연은 표의 평균 중앙값 비율이다. 개별 paired effect도 모두 같은 방향이다.
주 지표는 publisher의 fill 시작부터 동일 ID를 **모든 구독자가 GPU checksum까지 완료한 시점**이다.

원시 자료와 자동 보고서:

- [전체 36조건 보고서](../../../log/hermos/g5/pynitros-comparison-full-01/results/report.md)
- [반복별 summary](../../../log/hermos/g5/pynitros-comparison-full-01/results/summary.json)
- [18개 paired effects](../../../log/hermos/g5/pynitros-comparison-full-01/results/comparisons.json)
- [workload별 집계 및 CPU/PSS](../../../log/hermos/g5/pynitros-comparison-full-01/aggregate.json)
- [출처·종료 검증](../../../log/hermos/g5/pynitros-comparison-full-01/validation.json)
- [원시 timestamp 독립 재계산](../../../log/hermos/g5/pynitros-comparison-full-01/raw-audit.json)
- [device session](../../../log/hermos/g5/pynitros-comparison-full-01/device-session.json)

**비교한 구현과 조건**

- HERM0S: 현재 미커밋 소스를 포함한 새 Release/BUILD_TESTING=OFF 복사 설치.
  outer HEAD `93524d2ca1db9a2e215006fd9955d5dc29833555`, backend HEAD
  `631a27917686fabf28a9e9d3b178f47a02553a3c`만으로 전체 소스를 식별할 수 없으므로
  [1,000개 source hash와 254개 artifact hash](../../../log/hermos/g5/pynitros-comparison-full-01/results/provenance.json)
  및 같은 디렉터리의 `sources.tar.gz`를 보존했다.
- PyNITROS: NVIDIA `isaac_ros_nitros` v4.6-0,
  `ddeee2f3a1be0342588f57bcbed115d71b6f1db4`.
  공식 메시지는 `isaac_ros_common` v4.6-0 `a0705d84c865f71d7a9e0a29e17c569d4245efed`.
  **공식 무수정 배포본이 아니라 아래 compatibility delta를 적용한 비교본**이다.
- Thor aarch64, kernel `6.8.12-1021-tegra`, Humble, NVIDIA driver 595.78,
  CUDA toolkit/Torch 13.2, Torch `2.13.0+cu132`, CUDA Python bindings `13.3.1`,
  numpy `1.26.4`, posix_ipc `1.3.0`. 동일 allowed CPU affinity 0–13을 상속한다.
  전력/클록을 강제로 고정하지 않았으며 실제 thread/frequency snapshots를 저장했다.
- 크기 64 KiB/4 MiB/24,883,200 bytes, 구독자 1/8, 각 프로세스 별도 실행.
  두 경로 모두 16 pool blocks, BEST_EFFORT depth 4, Fast DDS, 30 Hz ROS timer.
  64회 warmup 후 300회 측정, 3회 반복. workload 순서는 seed로 고정하고
  첫째/셋째 반복은 PyNITROS→HERM0S, 둘째는 HERM0S→PyNITROS다.
- 각 payload는 평탄한 uint8 데이터이며 첫 8 bytes가 sequence다.
  PyNITROS Image는 `mono8`, height=1, width=payload bytes로 표현한다.
  4K는 RGB 영상과 같은 byte 수를 뜻하며 실제 영상 알고리즘을 실행한 것은 아니다.
- 동일 `torch.sum(dtype=int64)`와 completion event wait를 사용한다.
  GPU 완료 timestamp 뒤 sequence/checksum 검증용 16-byte scalar D2H가 있다.

**공정성 및 해석 경계**

HERM0S는 loan을 빌려 shared GPU storage에 직접 fill한다. PyNITROS는 재사용하는 입력 Tensor에
fill한 뒤 공식 Image builder가 shared pool로 D2D copy한다. 이 복사와 descriptor 작성은 timed
구간에 포함한다. 따라서 지원되는 application API 경로의 비교이며 순수 transport-only 비교가 아니다.
입력 Tensor를 받는 실제 응용에서 HERM0S도 추가 복사가 필요하면 별도 variant가 필요하다.

PyNITROS 사용자 callback은 ready wait/import 이후이며 HERM0S callback은 map 이전이다.
따라서 callback-entry 수치로 transport 우열을 주장하지 않는다. 두 경로 모두 동일 GPU 연산을
끝낸 시점까지 재므로 주 완료 지표에는 mapping/synchronization 비용이 포함된다.

PyNITROS는 warmup 이후 block별 import/event cache를 사용하고 HERM0S는 read마다 strict import한다.
HERM0S block reuse grace는 100 ms, PyNITROS는 기본 1 ms를 유지했다.
16 blocks·30 Hz에서 nominal slot rotation은 약 533 ms이며 이 실행에서는 손실이 없었다.
정책 차이를 숨기거나 동일 수명·복구 보장을 검증했다고 주장하지 않는다.

publisher CPU 비용의 run 중앙값은 PyNITROS **1.198–1.376 ms/관측행**,
HERM0S **1.692–2.295 ms/관측행**이다. process counter 구간 값이며 함수별 timing은 아니다.
host PSS 합은 두 경로 모두 대략 1구독자 1,071 MiB, 8구독자 4,035–4,038 MiB다.
Torch/프로세스 기본 비용을 포함하는 종료 전 snapshots로, GPU physical memory나 장기 누수 검증이 아니다.
PyNITROS의 추가 input allocation 및 VMM 크기는 publisher manifest에 별도로 보존한다.

관측은 기존 metadata/map 비용 진단과 일치하지만 이번 실험에서 내부 구간별 인과 기여를 분리한 것은 아니다.
다음 성능 variant의 우선순위는 native metadata 처리와 bounded import cache다.
CPU reclaim/P3는 변경하지 않았다. NITROS C++ 동일 프로세스 구성 및 최신 ROS 2 CUDA backend는 실행하지 않았다.

**PyNITROS compatibility delta**

[prepare_upstream.py](prepare_upstream.py)가 archive SHA를 확인하고 원본과 수정본을 분리한다.
전체 diff는 [compatibility.patch](../../../build/hermos/g5/pynitros-comparison-01/upstream/compatibility.patch),
원본/수정 hash는 [manifest](../../../install/hermos/g5/pynitros-comparison-01/python/comparison-upstream.json)에 있다.

1. subscriber가 첫 event 하나만 기다리던 코드를 현재 handle별 event cache로 수정했다.
   두 block을 번갈아 수신하는 host 회귀시험으로 현재 event wait와 재사용을 확인했다.
2. callback checksum 예외에서도 `postprocess()`가 read ref를 반환하도록 `finally`를 추가했다.
3. builder/subscriber cleanup을 명시적 idempotent `close()`로 노출하고
   builder의 process-wide `cudaDeviceReset()`을 제거했다. owned FD/VMM/event/SHM cleanup은 유지했다.
4. 두 메시지 패키지에서 version-info를 위한 `isaac_ros_common` build 의존만 제거했다.
   메시지 schema는 수정하지 않았다. 버전 정보는 비교 manifest가 보존한다.

별도의 benchmark adapter는 publisher가 자신의 supervisor와 그 descendants에만 ptrace를 허용해
Yama에서 sibling `pidfd_getfd`를 가능하게 한다. 전역 sysctl/capability는 바꾸지 않았다.
fill은 builder stream의 Torch ExternalStream에서 수행해 D2D와 순서를 보장한다.

PyNITROS는 pool의 모든 SHM/semaphore를 ACK 전 생성하고 자기 이름/inode 목록을 별도로 기록한다.
등록의 빈 HERM0S inventory는 supervisor-managed HERM0S metadata/socket이 없다는 의미다.
PyNITROS에 HERM0S의 GPU inventory recovery 계약을 적용했다고 주장하지 않는다.
99개 cleanup 기록에서 owned resource cleanup을 확인했고 전체 private namespace는 worker 종료로 회수했다.
CUDA 내부 SHM 등 모든 private 파일을 직접 unlink한 것은 아니다.

**재현 및 검증**

처음 준비할 때 workspace root에서 아래를 실행한다. 기존 빌드/설치 경로가 있고 compilation inputs가
달라졌다면 기존 산출물을 덮지 말고 새 stage를 사용해야 한다. 아래 build script는 이 실험의 고정 stage다.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m experiments.g5.pynitros_comparison.prepare_upstream
python3 -m pip install --no-deps \
  --target install/hermos/g5/pynitros-comparison-01/python posix_ipc==1.3.0
bash experiments/g5/pynitros_comparison/build.sh

unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH PYTHONPATH LD_LIBRARY_PATH LD_PRELOAD
source /opt/ros/humble/setup.bash
CMAKE_BUILD_PARALLEL_LEVEL=2 colcon \
  --log-base log/hermos/g5/pynitros-comparison-build-01/upstream-build build \
  --executor sequential \
  --base-paths build/hermos/g5/pynitros-comparison-01/upstream/messages \
  --build-base build/hermos/g5/pynitros-comparison-01/upstream-messages \
  --install-base install/hermos/g5/pynitros-comparison-01/upstream \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
    -DAMENT_CMAKE_SYMLINK_INSTALL=OFF -DPython3_EXECUTABLE=/usr/bin/python3
```

선택 설치본이 현재 소스와 일치하면 새 결과 디렉터리로 반복 실행할 수 있다.
다른 CUDA/DDS/device 작업과 동시에 실행하거나 측정 중 코드를 수정하지 않는다.

```bash
source experiments/g5/pynitros_comparison/environment.sh
python3 phase4_gpu_core_probe/repair/session/run_device.py \
  "$PWD/log/hermos/g5/pynitros-comparison-new" \
  python3 -m experiments.g5.pynitros_comparison.run \
  --output "$PWD/log/hermos/g5/pynitros-comparison-new/results"
```

실제 사용한 stage는 `pynitros-comparison-smoke-01`, `pynitros-comparison-full-01`이다.
smoke는 `--sizes 65536 --subscribers 1 --samples 16 --warmup 16 --repeats 1`을 사용했다.
kernel은 현재 소스에서 새로 빌드했고 source-before 832개 입력을 확인한 정식 runner로 실행했다.
runner/test/rmmod exit 0, unload 직전 refcount 0, host의 기존 module/socket/metadata 상태 보존을 확인했다.

host 검증은 새 시나리오 28 tests가 실제 CTest `test_pynitros_comparison`에서 PASS했고,
fanout/evaluation을 포함한 관련 pytest 105 tests도 PASS했다. 테스트 디렉터리 사이의 같은 모듈 이름은
`--import-mode=importlib`로 구분한다. 새로운 테스트 target은 기존 G5 adapter CMake에 연결했다.

```bash
PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -m pytest \
  --import-mode=importlib -p no:cacheprovider -q \
  experiments/g5/pynitros_comparison/test \
  experiments/g5/gpu_fanout/test experiments/g5/evaluation/test
```

원시 timestamp에서 36조건의 all-reader 평균/p99를 독립적으로 재계산해 summary와 0 ns 차이를
확인했다. 300 samples의 p99는 약 3개 tail 관측에 의존하는 탐색적 값이다.
30 Hz paced 결과로 최대 처리량, 통계적 유의성, 장시간 안정성, 실제 VLN 성능을 주장하지 않는다.
