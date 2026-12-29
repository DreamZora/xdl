import spinal.core._

class Matrix(rows: Int, cols: Int) extends Component {
  val lhs = in Bits(6*rows bits)
  val rhs = in Bits(6*cols bits)
  val col = in UInt(3 bits)
  val partial = out Bits(6*rows*cols bits)
  val total = out Bits(7*rows*cols bits)
  val picked = out Bits(7*rows bits)
  val hit = out Bool()

  val a = lhs.subdivideIn(3 bits)
  val b = rhs.subdivideIn(3 bits)
  hit := col < cols
  picked := 0
  for (r <- 0 until rows; c <- 0 until cols) {
    val i = r*cols + c
    val p = a(2*r).asUInt * b(c).asUInt
    val sum = p +^ (a(2*r + 1).asUInt * b(cols + c).asUInt)
    partial(6*i, 6 bits) := p.asBits
    total(7*i, 7 bits) := sum.asBits
    when(col === c) { picked(7*r, 7 bits) := sum.asBits }
  }
}
