import chisel3._

class Trial(w: Int) extends RawModule {
  val clk = IO(Input(Clock()))
  val rst = IO(Input(Bool()))
  val a_valid = IO(Input(Bool()))
  val a_last = IO(Input(Bool()))
  val a_data = IO(Input(UInt(w.W)))
  val a_ready = IO(Output(Bool()))
  val b_valid = IO(Input(Bool()))
  val b_last = IO(Input(Bool()))
  val b_data = IO(Input(UInt(w.W)))
  val b_ready = IO(Output(Bool()))
  val out_ready = IO(Input(Bool()))
  val out_valid = IO(Output(Bool()))
  val out_last = IO(Output(Bool()))
  val out_data = IO(Output(UInt(w.W)))
  val out_b = IO(Output(Bool()))

  withClockAndReset(clk, rst) {
    val locked = RegInit(false.B)
    val turn_b = RegInit(false.B)
    val sel_b = Mux(locked, turn_b, b_valid && (!a_valid || turn_b))
    val present = Mux(sel_b, b_valid, a_valid)
    val tail = Mux(sel_b, b_last, a_last)
    out_valid := present
    out_last := present && tail
    out_data := Mux(present, Mux(sel_b, b_data, a_data), 0.U)
    out_b := present && sel_b
    a_ready := present && !sel_b && out_ready
    b_ready := present && sel_b && out_ready

    // BEGIN control
    val finish = tail && out_ready
    locked := Mux(present, !finish, locked)
    when(present) { turn_b := Mux(finish, !sel_b, sel_b) }
    // END control
  }
}
