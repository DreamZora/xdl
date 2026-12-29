import chisel3._

class Trial extends RawModule {
  val clk = IO(Input(Clock()))
  val rst = IO(Input(Bool()))
  val en = IO(Input(Bool()))
  val home = IO(Input(Bool()))
  val ab = IO(Input(UInt(2.W)))
  val pos_q = IO(Output(UInt(4.W)))
  val tick = IO(Output(Bool()))

  withClockAndReset(clk, rst) {
    val prev = RegInit(0.U(2.W))
    val count = RegInit(0.U(4.W))
    val pulse = RegInit(false.B)
    val moved = en && ab =/= prev
    when(home || en) { prev := ab }
    when(home) { count := 0.U }
      .elsewhen(moved) { count := count + 1.U }
    pulse := !home && moved
    pos_q := count
    tick := pulse
  }
}
