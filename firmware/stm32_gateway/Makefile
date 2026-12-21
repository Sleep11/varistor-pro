CC      ?= gcc
CFLAGS  ?= -std=c99 -Wall -Wextra -Werror -O2 -Iinclude
LDFLAGS ?= -lm

CORE_SRCS = src/protocol_v3.c src/modbus_rtu.c src/gateway_fsm.c

.PHONY: all test sim clean

all: test sim

test: build/test_gateway_host.exe
	./build/test_gateway_host.exe

sim: build/gateway_stdio_sim.exe

build/test_gateway_host.exe: $(CORE_SRCS) tests/test_gateway_host.c
	@mkdir -p build
	$(CC) $(CFLAGS) $(CORE_SRCS) tests/test_gateway_host.c -o $@ $(LDFLAGS)

build/gateway_stdio_sim.exe: $(CORE_SRCS) tests/gateway_stdio_sim.c
	@mkdir -p build
	$(CC) $(CFLAGS) $(CORE_SRCS) tests/gateway_stdio_sim.c -o $@ $(LDFLAGS)

clean:
	rm -rf build
