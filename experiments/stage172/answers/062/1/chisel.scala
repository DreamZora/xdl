import chisel3._

class Trial(w: Int, swap: Boolean, lockA: Boolean) extends RawModule {
  val req = IO(Input(Bool()))
  val bank = IO(Input(Bool()))
  val admin = IO(Input(Bool()))
  val peek = IO(Input(Bool()))
  val has_a = IO(Input(Bool()))
  val has_b = IO(Input(Bool()))
  val word_a = IO(Input(UInt(w.W)))
  val word_b = IO(Input(UInt(w.W)))
  val deny = IO(Output(Bool()))
  val retry = IO(Output(Bool()))
  val data = IO(Output(UInt(w.W)))
  val take_a = IO(Output(Bool()))
  val take_b = IO(Output(Bool()))

  val is_b = if (swap) !bank else bank
  val available = Mux(is_b, has_b, has_a)

  // BEGIN access
  val limited = if (lockA) !is_b else is_b
  // END access
  val blocked = limited && !admin
  val success = req && !blocked && available
  val pop = success && !peek
  deny := req && blocked
  retry := req && !blocked && !available

  // BEGIN delivery
  val front = Mux(is_b, word_b, word_a)
  data := Mux(success, front, 0.U)
  take_a := pop && !is_b
  take_b := pop && is_b
  // END delivery
}
