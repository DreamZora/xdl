import chisel3._

class EventBridge extends Trial {
  val clk_src = IO(Input(Clock()))
  val clk_dst = IO(Input(Clock()))
  val rst_n = IO(Input(Bool()))
  val vi = IO(Input(Bool()))
  val ro = IO(Input(Bool()))
  val ri = IO(Output(Bool()))
  val vo = IO(Output(Bool()))

  val resetBoth = (!rst_n).asAsyncReset
  def sync(clock: Clock, bit: Bool): Bool = withClockAndReset(clock, resetBoth) {
    RegNext(RegNext(bit, false.B), false.B)
  }

  val srcUp = sync(clk_src, true.B)
  val dstUp = sync(clk_dst, true.B)
  // Start sampling peer readiness only after two local edges.
  val srcStarted = sync(clk_src, srcUp && dstUp)
  val dstStarted = sync(clk_dst, dstUp && srcUp)
  val request = withClockAndReset(clk_src, resetBoth) { RegInit(false.B) }
  val accepted = withClockAndReset(clk_dst, resetBoth) { RegInit(false.B) }
  val returned = sync(clk_src, accepted)
  val pending = sync(clk_dst, request)

  ri := srcStarted && request === returned
  vo := dstStarted && pending =/= accepted
  when(vi && ri) { request := !request }
  when(vo && ro) { accepted := pending }
}
