import spinal.core._

class Endpoints(base: Int, n: Int) extends SingleClock {
  val req, wr, allow = in Bool()
  val addr = in UInt(8 bits)
  val wd = in Bits(8 bits)
  val ack, err, irq = out Bool()
  val rd = out Bits(8 bits)

  val bus = new ClockingArea(sync) {
    val slots = Vec.fill(n)(Reg(Bits(8 bits)) init 0)
    val hits = Vec.tabulate(n)(i => addr === (base + 4*i))
    ack := req && allow
    err := ack && !hits.asBits.orR
    irq := slots.asBits.orR
    rd := 0
    for (i <- 0 until n) {
      when(ack && hits(i)) {
        when(wr) {
          slots(i) := wd
        } otherwise {
          rd := slots(i)
          slots(i) := 0
        }
      }
    }
  }
}
