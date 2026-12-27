"""Check the generated AXI-Lite control window with split and held transfers."""
from .firmware import GPIO, RESULT, UART, WATCHDOG
from .system import events


def check(compiler, work):
    default = dict(rst_n=1, awvalid=0, awaddr=0, awprot=0, wvalid=0, wdata=0, wstrb=0,
                   bready=1, arvalid=0, araddr=0, arprot=0, rready=1,
                   tx_ready=1, pin_sync=0, busy=0, done=0, error=0)
    commands = 0

    def require(pins, **expected):
        for pin, value in expected.items():
            if pins[pin] != value:
                raise ValueError(f"tick {commands}: {pin}={pins[pin]}, expected {value}")

    with events(compiler, work, ["DmaControl.xdl", "--lib", "BoardIo.xdl"]) as sample:
        def tick(**values):
            nonlocal commands
            commands += 1
            inputs = default | values
            return [sample(inputs | dict(clk=level)) for level in (0,1)]

        def pair(addr, word, strobe=15, **values):
            return tick(awvalid=1, awaddr=addr, wvalid=1, wdata=word, wstrb=strobe, **values)

        tick(rst_n=0)
        tick()
        tick()
        invalid = [(UART, 0x99, 1, 1), (UART, 0x55, 15, 0), (UART, 256, 15, 1),
                   (GPIO, 4, 15, 1), (WATCHDOG, 0x5a, 15, 1), (RESULT, 3, 15, 1),
                   (RESULT+4, 1, 15, 1)]
        for address, word, mask, ready in invalid:
            pre, post = pair(address, word, mask, tx_ready=ready)
            require(pre, awready=1, wready=1, push=0)
            require(post, bvalid=1, bresp=2, pad_drive=0, reboot=0, success=0, failure=0)
            tick()
        _, post = tick(arvalid=1, araddr=RESULT+4)
        require(post, rvalid=1, rresp=2, rdata=0)
        # Delayed W and a stalled B must not trigger duplicate FIFO writes.
        _, post = tick(awvalid=1, awaddr=UART)
        require(post, bvalid=0, push=0)
        pre, post = tick(wvalid=1, wdata=0x3a, wstrb=15)
        require(pre, push=1, payload=0x3a)
        require(post, bvalid=1, bresp=0, push=0)
        for _ in range(3):
            pre, post = pair(UART, 0xb5, bready=0)
            for row in [pre, post]:
                require(row, push=0, awready=0, wready=0, bvalid=1, bresp=0)
        tick()
        # W before AW and the opposite read direction in the same cycle.
        tick(wvalid=1, wdata=3, wstrb=15)
        _, post = tick(awvalid=1, awaddr=GPIO, arvalid=1, araddr=GPIO)
        require(post, bvalid=1, bresp=0, pad_drive=1, pad_data=1, rvalid=1, rdata=0)
        tick()
        _, post = tick(arvalid=1, araddr=GPIO, pin_sync=1)
        require(post, rvalid=1, rresp=0, rdata=7)
        pair(WATCHDOG, 0xa5)
        armed = commands
        for _ in range(63):
            require(tick()[1], reboot=0, cause=0)
        _, post = pair(WATCHDOG, 0xa5)
        require(post, reboot=0, cause=0, bvalid=1, bresp=0)
        refreshed = commands
        for _ in range(63):
            require(tick()[1], reboot=0, cause=0)
        require(tick()[1], reboot=1, cause=1)
        expired = commands
        require(tick()[1], reboot=0, cause=1, pad_drive=0, pad_data=0)
        require(tick(rst_n=0)[0], reboot=0, cause=0)
    return dict(ticks=commands, write_errors=len(invalid), read_errors=1,
                held_response=3, arm=armed, refresh=refreshed, timeout=expired)
