import spinal.core._

class Trial(w: Int, slotA: Int, slotB: Int, lockA: Boolean, lockB: Boolean)
    extends Component {
  require(w > 0 && slotA >= 0 && slotA <= 3 && slotB >= 0 && slotB <= 3 && slotA != slotB)

  val clk, rst, valid, admin = in Bool()
  val addr = in UInt(2 bits)
  val data, mask = in UInt(w bits)
  val grant_a, grant_b, fault = out Bool()
  val value_a, value_b = out UInt(w bits)

  val sync = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val targets = new ClockingArea(sync) {
    // BEGIN storage
    val a = Reg(UInt(w bits)) init 0
    val b = Reg(UInt(w bits)) init 0
    // END storage
    val nonempty = valid && mask.orR
    val hitA = nonempty && (addr === slotA) && (if (lockA) admin else True)
    when(hitA) { a := (a & ~mask) | (data & mask) }
    value_a := a
    grant_a := hitA

    // BEGIN target
    val hitB = nonempty && (addr === slotB) && (if (lockB) admin else True)
    when(nonempty && (addr === slotB)) { b := (b & ~mask) | (data & mask) }
    value_b := b
    grant_b := hitB
    fault := valid && !(hitA || hitB)
    // END target
  }
}
