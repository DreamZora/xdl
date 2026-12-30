import chisel3._

class Trial(w: Int, slotA: Int, slotB: Int, lockA: Boolean, lockB: Boolean)
    extends RawModule {
  require(w > 0 && slotA >= 0 && slotA <= 3 && slotB >= 0 && slotB <= 3 && slotA != slotB)

  val clk     = IO(Input(Clock()))
  val rst     = IO(Input(Bool()))
  val valid   = IO(Input(Bool()))
  val admin   = IO(Input(Bool()))
  val addr    = IO(Input(UInt(2.W)))
  val data    = IO(Input(UInt(w.W)))
  val mask    = IO(Input(UInt(w.W)))
  val grant_a = IO(Output(Bool()))
  val grant_b = IO(Output(Bool()))
  val fault   = IO(Output(Bool()))
  val value_a = IO(Output(UInt(w.W)))
  val value_b = IO(Output(UInt(w.W)))

  withClockAndReset(clk, rst) {
    // BEGIN storage
    val a = RegInit(0.U(w.W))
    val b = RegInit(0.U(w.W))
    // END storage
    val nonempty = valid && mask.orR
    val hitA = nonempty && (addr === slotA.U) && (if (lockA) admin else true.B)
    when(hitA) { a := (a & ~mask) | (data & mask) }
    value_a := a
    grant_a := hitA

    // BEGIN target
    val hitB = nonempty && (addr === slotB.U) && (if (lockB) admin else true.B)
    when(nonempty && (addr === slotB.U)) { b := (b & ~mask) | (data & mask) }
    value_b := b
    grant_b := hitB
    fault := valid && !(hitA || hitB)
    // END target
  }
}
