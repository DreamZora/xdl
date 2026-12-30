import chisel3._

class Trial(w: Int, cross: Boolean) extends RawModule {
  val clk = IO(Input(Clock()))
  val rst = IO(Input(Bool()))
  val push = IO(Input(Bool()))
  val pick_b = IO(Input(Bool()))
  val admin = IO(Input(Bool()))
  val cmd_a = IO(Input(UInt(w.W)))
  val cmd_b = IO(Input(UInt(w.W)))
  val take_a = IO(Input(Bool()))
  val take_b = IO(Input(Bool()))
  val ready = IO(Output(Bool()))
  val valid_a = IO(Output(Bool()))
  val valid_b = IO(Output(Bool()))
  val denied = IO(Output(Bool()))
  val payload = IO(Output(UInt(w.W)))

  withClockAndReset(clk, rst) {
    val va = RegInit(false.B)
    val vb = RegInit(false.B)
    val fault = RegInit(false.B)
    // BEGIN storage
    val qa = RegInit(0.U(w.W))
    val qb = RegInit(0.U(w.W))
    // END storage

    val toB = if (cross) !pick_b else pick_b
    val room = (!va || take_a) && (!vb || take_b)
    val loadA = room && push && !toB
    val loadB = room && push && toB && admin
    when(room) {
      va := loadA
      vb := loadB
    }
    fault := room && push && toB && !admin
    ready := room
    valid_a := va
    valid_b := vb
    denied := fault

    // BEGIN route
    val dataA = if (cross) cmd_b else cmd_a
    val dataB = if (cross) cmd_a else cmd_b
    when(loadA) { qa := dataA }
    when(loadB) { qb := dataB }
    payload := Mux(va, qa, Mux(vb, qb, 0.U))
    // END route
  }
}
