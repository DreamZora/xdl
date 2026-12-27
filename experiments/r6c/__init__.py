"""R6c engineering profiles. Widths are shared, stimuli and oracles are independent."""

CMD = dict(start=1, ack=1, src=32, dst=32, length=32)
STATUS = dict(busy=1, done=1, error=1, irq=1)
MASTER = dict(awvalid=1, awid=1, awaddr=32, awlen=8, awsize=3, awburst=2,
              wvalid=1, wdata=32, wstrb=4, wlast=1, bready=1,
              arvalid=1, arid=1, araddr=32, arlen=8, arsize=3, arburst=2, rready=1)
SLAVE = dict(awready=1, wready=1, bvalid=1, bid=1, bresp=2,
             arready=1, rvalid=1, rid=1, rdata=32, rresp=2, rlast=1)
INPUTS = dict(rst=1) | CMD | SLAVE
OUTPUTS = STATUS | MASTER
