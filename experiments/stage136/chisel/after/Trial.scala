import chisel3._
import chisel3.util.Cat
import circt.stage.ChiselStage
import java.nio.file.{Files, Path}

class Sample extends Bundle {
  val data = UInt(8.W)
  val tag = UInt(6.W)
  val error = Bool()
  val last = Bool()
}

class Trial extends RawModule {
  val clk_src = IO(Input(Clock()))
  val clk_dst = IO(Input(Clock()))
  val rst_n = IO(Input(Bool()))
  val va = IO(Input(Bool()))
  val a = IO(Input(new Sample))
  val vb = IO(Input(Bool()))
  val b = IO(Input(new Sample))
  val stop = IO(Input(Bool()))
  val ra = IO(Output(Bool()))
  val rb = IO(Output(Bool()))
  val take = IO(Input(Bool()))
  val valid = IO(Output(Bool()))
  val data = IO(Output(UInt(8.W)))
  val tag = IO(Output(UInt(6.W)))
  val error = IO(Output(Bool()))
  val last = IO(Output(Bool()))

  val resetBoth = (!rst_n).asAsyncReset
  def sync[T <: Data](clock: Clock, next: T): T = withClockAndReset(clock, resetBoth) {
    val init = 0.U.asTypeOf(next)
    RegNext(RegNext(next, init), init)
  }

  val srcUp = sync(clk_src, true.B)
  val dstUp = sync(clk_dst, true.B)
  val srcStarted = sync(clk_src, srcUp && dstUp)
  val dstStarted = sync(clk_dst, dstUp && srcUp)

  // Two-bit Gray sequence 00, 01, 11, 10: parity selects the slot,
  // and pointers two entries apart are bitwise complements.
  def advance(gray: UInt): UInt = Cat(gray(0), !gray(1))
  val writeGray = withClockAndReset(clk_src, resetBoth) { RegInit(0.U(2.W)) }
  val readGray = withClockAndReset(clk_dst, resetBoth) { RegInit(0.U(2.W)) }
  val readSeen = sync(clk_src, Mux(srcUp, readGray, 0.U))
  val writeSeen = sync(clk_dst, Mux(dstUp, writeGray, 0.U))
  val writeReady = srcStarted && (writeGray =/= ~readSeen)
  val readValid = dstStarted && (readGray =/= writeSeen)

  val crossing = withClockAndReset(clk_src, resetBoth) {
    val bufA = Reg(new Sample)
    val bufB = Reg(new Sample)
    val haveA = RegInit(false.B)
    val haveB = RegInit(false.B)
    val preferB = RegInit(false.B)
    val stage = Reg(new Sample)
    val occupied = RegInit(false.B)
    val slots = Reg(Vec(2, new Sample))

    val chooseB = haveB && (!haveA || preferB)
    val move = (haveA || haveB) && !stop && (!occupied || writeReady)
    ra := !haveA || (move && !chooseB)
    rb := !haveB || (move && chooseB)
    when(ra) {
      haveA := srcUp && va
      when(srcUp && va) { bufA := a }
    }
    when(rb) {
      haveB := srcUp && vb
      when(srcUp && vb) { bufB := b }
    }

    // Keep a stalled winner; rotate priority only after it advances.
    when(haveA || haveB) { preferB := chooseB ^ move }
    when(occupied && writeReady) {
      slots(writeGray.xorR) := stage
      writeGray := advance(writeGray)
      occupied := false.B
    }
    when(move) {
      stage := Mux(chooseB, bufB, bufA)
      occupied := true.B
    }
    slots
  }

  withClockAndReset(clk_dst, resetBoth) {
    val local = Reg(Vec(2, new Sample))
    val count = RegInit(0.U(2.W))
    valid := count =/= 0.U
    val output = Mux(valid, local.head, 0.U.asTypeOf(new Sample))
    data := output.data
    tag := output.tag
    error := output.error
    last := output.last

    val pop = valid && take
    val push = readValid && (count < 2.U || pop)
    val kept = count - pop.asUInt
    count := kept + push.asUInt
    when(pop) { local(0) := local(1) }
    when(push) {
      local(kept(0)) := crossing(readGray.xorR)
      readGray := advance(readGray)
    }
  }
}

object Emit {
  def main(args: Array[String]): Unit = {
    Files.writeString(Path.of(args(0), "Trial.fir"), ChiselStage.emitCHIRRTL(new Trial))
  }
}
