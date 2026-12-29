import spinal.core._

class ShiftFifo(w: Int, depth: Int, replace: Boolean) extends SingleClock {
  val vi, ro = in Bool()
  val di = in Bits(w bits)
  val ri, vo = out Bool()
  val dout = out Bits(w bits)

  val fifo = new ClockingArea(sync) {
    val slots = Vec.fill(depth)(Reg(Bits(w bits)) init 0)
    val count = Reg(UInt(log2Up(depth + 1) bits)) init 0
    vo := count =/= 0
    ri := (count < depth) || (if (replace) ro else False)
    dout := Mux(vo, slots.head, B(0, w bits))

    val push = vi && ri
    val pop = ro && vo
    val tail = count - pop.asUInt
    when(push =/= pop) {
      count := tail + push.asUInt
    }
    for (i <- 0 until depth) {
      if (i + 1 < depth) {
        when(pop) { slots(i) := slots(i + 1) }
      }
      // A concurrent enqueue takes priority over the shift at the new tail.
      when(push && tail === i) { slots(i) := di }
    }
  }
}
