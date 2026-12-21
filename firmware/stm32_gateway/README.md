# VaristorPro STM32 安全控制网关固件核心骨架（C99）

本目录提供面向 **STM32F407 / STM32H743** 的协议 `0.3` + `Modbus RTU` 双链路安全控制网关核心固件（零动态内存 `malloc`，硬件抽象层解耦，支持在 PC 主机上用 GCC 编译并直接与 Python 上位机 `TestCoordinator` 跑通跨语言联调测试）。

## 目录结构

```text
firmware/stm32_gateway/
├── include/
│   ├── protocol_v3.h          # 上行协议 0.3：CRC-16/CCITT-FALSE 与严格 ASCII 解析/组帧
│   ├── modbus_rtu.h           # 下行 Modbus RTU V1.02：CRC-16/MODBUS、t1.5/t3.5 计算与 FC03/04/06/16
│   └── gateway_fsm.h          # Fail-Safe 安全状态机与硬件抽象回调表 (gw_hal_t)
├── src/
│   ├── protocol_v3.c
│   ├── modbus_rtu.c
│   ├── gateway_fsm.c
│   └── stm32_port_example.c   # STM32F4/H7 HAL 移植参考（UART DMA + TC DE/RE + TIM6 t3.5 + MAX706）
├── tests/
│   ├── test_gateway_host.c    # C99 主机单元测试（覆盖 CRC/Modbus/状态机/看门狗/联锁故障）
│   └── gateway_stdio_sim.c    # STDIO 联调桥，供 Python TestCoordinator 直接端到端驱动
└── Makefile
```

## 本地编译与自测（MSYS2 / MinGW / Linux GCC）

```bash
cd firmware/stm32_gateway
make test   # 编译并以 -Wall -Wextra -Werror 运行全部 C 单元测试
make sim    # 构建供 Python 跨语言联调的 gateway_stdio_sim.exe
```

## 安全边界说明

- `stm32_port_example.c` 仅为移植参考，接入真实硬件前必须完成 [双链路通信协议联合评审与软硬件实现清单.md](../../docs/hardware/双链路通信协议联合评审与软硬件实现清单.md) 中的 `T1–T4` 全部门禁测试。
- 固件默认采用 **混合双通道策略**：主升压经 16 位隔离 DAC（`0–10V`），主测控经独立低端 24 位 Σ-Δ ADC 与纯硬件过流比较器，下行 Modbus RTU 用于电源自检、故障字监控、限流预设与冗余软关断。
