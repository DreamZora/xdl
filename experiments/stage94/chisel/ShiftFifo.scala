import chisel3._
import chisel3.util.log2Ceil

class ShiftFifo(width: Int, depth: Int, replace: Boolean) extends ClockedTrial {
  val vi = IO(Input(Bool()))
  val di = IO(Input(UInt(width.W)))
  val ro = IO(Input(Bool()))
  val ri = IO(Output(Bool()))
  val vo = IO(Output(Bool()))
  val dout = IO(Output(UInt(width.W)))

  withClockAndReset(clk, rst) {
    val slots = RegInit(VecInit(Seq.fill(depth)(0.U(width.W))))
    val count = RegInit(0.U(log2Ceil(depth + 1).W))
    ri := count < depth.U || (replace.B && ro)
    vo := count =/= 0.U
    dout := Mux(vo, slots.head, 0.U)

    val push = vi && ri
    val pop = vo && ro
    val kept = count - pop.asUInt
    count := kept + push.asUInt
    for (i <- 0 until depth) {
      if (i + 1 < depth) {
        when(pop) { slots(i) := slots(i + 1) }
      }
      // The new tail overrides the shift, including on a full replacement.
      when(push && kept === i.U) { slots(i) := di }
    }
  }
}
