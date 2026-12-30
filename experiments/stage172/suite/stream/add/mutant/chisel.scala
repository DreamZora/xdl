import chisel3._

class Trial(w: Int) extends RawModule {
  require(w > 0)
  val clk = IO(Input(Clock()))
  val rst = IO(Input(Bool()))
  val vi = IO(Input(Bool()))
  val di = IO(Input(UInt(w.W)))
  val mirror = IO(Input(Bool()))
  val ra = IO(Input(Bool()))
  val rb = IO(Input(Bool()))
  val ri = IO(Output(Bool()))
  val va = IO(Output(Bool()))
  val da = IO(Output(UInt(w.W)))
  val vb = IO(Output(Bool()))
  val db = IO(Output(UInt(w.W)))

  withClockAndReset(clk, rst) {
    val held = RegInit(0.U(w.W))
    // BEGIN slot
    val pa = RegInit(false.B)
    val pb = RegInit(false.B)
    val room = (!pa && !pb) || (ra && (!pb || rb))
    val take = room && vi
    pa := take || (pa && !ra)
    pb := (take && mirror) || (pb && !rb)
    vb := pb
    db := Mux(pb, held, 0.U)
    // END slot
    when(take) { held := di }
    ri := room
    va := pa
    da := Mux(pa, held, 0.U)
  }
}
