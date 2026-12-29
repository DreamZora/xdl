import spinal.core._
import spinal.lib.{OHMasking, OHToUInt, UIntToOh}

class Arbiter(n: Int) extends SingleClock {
  val req = in Bits(n bits)
  val ro = in Bool()
  val grant = out Bits(n bits)

  val arb = new ClockingArea(sync) {
    val start, held = Reg(UInt(log2Up(n) bits)) init 0
    val locked = Reg(Bool()) init False
    val winner = OHMasking.roundRobin(req, UIntToOh(start, n))
    grant := Mux(locked, UIntToOh(held, n), winner)

    when(grant.orR) {
      locked := !ro
      when(ro) {
        start := OHToUInt(grant.rotateLeft(1))
      } otherwise {
        held := OHToUInt(grant)
      }
    }
  }
}
