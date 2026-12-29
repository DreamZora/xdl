import spinal.core._
import spinal.lib.BufferCC

case class Capture() extends Bundle {
  val data = Bits(8 bits)
  val tag = Bits(6 bits)
  val error, last = Bool()
}

// The two-bit Gray sequence is 00, 01, 11, 10. Its parity selects the slot.
class Cursor extends Area {
  val gray = Reg(Bits(2 bits)) init 0
  val slot = gray.xorR.asUInt
  def advance(): Unit = { gray := gray(0) ## !gray(1) }
}

class Trial extends Component {
  val clk_src, clk_dst, rst_n = in Bool()
  val va, vb, stop, take = in Bool()
  val a, b = in(Capture())
  val ra, rb, valid = out Bool()
  val io = out(Capture())
  noIoPrefix()

  val async = ClockDomainConfig(resetKind = ASYNC, resetActiveLevel = LOW)
  val srcUp, dstUp = Bool()
  val writeGray, readGray = Bits(2 bits)

  val src = new ClockingArea(ClockDomain(clk_src, rst_n, config = async)) {
    srcUp := BufferCC(True, False, 2)
    val running = new ClockEnableArea(srcUp) {
      val peerUp = BufferCC(dstUp, False, 2)
      val readSync = BufferCC(readGray, B"00", 2)
      val write = new Cursor
      writeGray := write.gray
      val slots = Vec.fill(2)(Reg(Capture()))
      // At distance two, both Gray bits are inverted.
      val writeReady = peerUp && write.gray =/= ~readSync

      val aBuf, bBuf, stage = Reg(Capture())
      val aFull, bFull, stageFull, preferB = Reg(Bool()) init False
      val chooseB = bFull && (!aFull || preferB)
      val move = (aFull || bFull) && !stop && (!stageFull || writeReady)
      when(aFull || bFull) { preferB := chooseB ^ move }

      ra := !aFull || (move && !chooseB)
      rb := !bFull || (move && chooseB)
      when(ra) {
        aFull := va
        when(va) { aBuf := a }
      }
      when(rb) {
        bFull := vb
        when(vb) { bBuf := b }
      }

      when(stageFull && writeReady) {
        slots(write.slot) := stage
        write.advance()
        stageFull := False
      }
      when(move) {
        stage := Mux(chooseB, bBuf, aBuf)
        stageFull := True
      }
    }
  }

  val dst = new ClockingArea(ClockDomain(clk_dst, rst_n, config = async)) {
    dstUp := BufferCC(True, False, 2)
    val running = new ClockEnableArea(dstUp) {
      val peerUp = BufferCC(srcUp, False, 2)
      val writeSync = BufferCC(writeGray, B"00", 2)
      val read = new Cursor
      readGray := read.gray

      // A slot stays stable from publication until its read pointer returns.
      val incoming = src.running.slots(read.slot)
      val head, tail = Reg(Capture()) addTag crossClockDomain
      val count = Reg(UInt(2 bits)) init 0
      valid := count =/= 0
      io := Mux(valid, head, head.getZero)
      val pop = valid && take
      val push = peerUp && read.gray =/= writeSync && (count < 2 || pop)
      val remaining = count - pop.asUInt
      count := remaining + push.asUInt
      when(pop) { head := tail }
      when(push) {
        when(remaining === 0) { head := incoming } otherwise { tail := incoming }
        read.advance()
      }
    }
  }
}

object Generate {
  def main(args: Array[String]): Unit = {
    SpinalConfig(targetDirectory = args(0), headerWithRepoHash = false)
      .generateSystemVerilog(new Trial)
  }
}
