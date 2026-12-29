import chisel3._
import chisel3.util.{log2Ceil, OHToUInt, PriorityEncoderOH}

class Arb(n: Int) extends ClockedTrial {
  val req = IO(Input(UInt(n.W)))
  val ro = IO(Input(Bool()))
  val grant = IO(Output(UInt(n.W)))

  withClockAndReset(clk, rst) {
    val start = RegInit(0.U(log2Ceil(n).W))
    val held = RegInit(0.U(n.W))
    val mask = VecInit((0 until n).map(i => i.U >= start)).asUInt
    val tail = req & mask
    val winner = PriorityEncoderOH(Mux(tail.orR, tail, req))
    grant := Mux(held.orR, held, winner)
    held := Mux(ro, 0.U, grant)
    when(ro && grant.orR) {
      start := Mux(grant(n - 1), 0.U, OHToUInt(grant) + 1.U)
    }
  }
}
