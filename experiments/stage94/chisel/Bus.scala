import chisel3._
import chisel3.util.Mux1H

class Bus(base: Int, n: Int) extends ClockedTrial {
  val req = IO(Input(Bool()))
  val wr = IO(Input(Bool()))
  val addr = IO(Input(UInt(8.W)))
  val wd = IO(Input(UInt(8.W)))
  val allow = IO(Input(Bool()))
  val ack = IO(Output(Bool()))
  val err = IO(Output(Bool()))
  val rd = IO(Output(UInt(8.W)))
  val irq = IO(Output(Bool()))

  withClockAndReset(clk, rst) {
    val slots = RegInit(VecInit(Seq.fill(n)(0.U(8.W))))
    val select = VecInit((0 until n).map(i => addr === (base + 4 * i).U))
    val hit = select.asUInt.orR
    ack := req && allow
    err := ack && !hit
    rd := Mux(ack && !wr && hit, Mux1H(select, slots), 0.U)
    irq := slots.asUInt.orR
    for (i <- 0 until n) {
      when(ack && select(i)) {
        slots(i) := Mux(wr, wd, 0.U)
      }
    }
  }
}
