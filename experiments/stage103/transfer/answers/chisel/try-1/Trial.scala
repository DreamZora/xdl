import chisel3._

class Trial extends RawModule {
  val clk = IO(Input(Clock()))
  val rst = IO(Input(Bool()))
  val en = IO(Input(Bool()))
  val home = IO(Input(Bool()))
  val ab = IO(Input(UInt(2.W)))
  val pos_q = IO(Output(UInt(4.W)))
  val tick = IO(Output(Bool()))
  val fault = IO(Output(Bool()))

  withClockAndReset(clk, rst) {
    val prev = RegInit(0.U(2.W))
    val count = RegInit(0.U(4.W))
    val pulse = RegInit(false.B)
    val invalid = RegInit(false.B)
    val changed = ab ^ prev
    val moved = en && changed.xorR
    // On a forward step the new low bit is the inverse of the old high bit.
    val forward = prev(1) ^ ab(0)
    when(home || en) { prev := ab }
    when(home) { count := 0.U }
      .elsewhen(moved) { count := Mux(forward, count + 1.U, count - 1.U) }
    pulse := !home && moved
    invalid := !home && en && changed.andR
    pos_q := count
    tick := pulse
    fault := invalid
  }
}
