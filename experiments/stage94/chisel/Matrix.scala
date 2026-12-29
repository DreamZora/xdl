import chisel3._
import chisel3.util.MuxLookup

class Matrix(rows: Int, cols: Int) extends Trial {
  val lhs = IO(Input(UInt((6 * rows).W)))
  val rhs = IO(Input(UInt((6 * cols).W)))
  val col = IO(Input(UInt(3.W)))
  val partial = IO(Output(UInt((6 * rows * cols).W)))
  val total = IO(Output(UInt((7 * rows * cols).W)))
  val picked = IO(Output(UInt((7 * rows).W)))
  val hit = IO(Output(Bool()))

  val a = lhs.asTypeOf(Vec(rows, Vec(2, UInt(3.W))))
  val b = rhs.asTypeOf(Vec(2, Vec(cols, UInt(3.W))))
  val first = Seq.tabulate(rows, cols)((i, j) => a(i)(0) * b(0)(j))
  val sums = Seq.tabulate(rows, cols)((i, j) => first(i)(j) +& (a(i)(1) * b(1)(j)))
  partial := VecInit(first.flatten).asUInt
  total := VecInit(sums.flatten).asUInt
  hit := col < cols.U
  picked := VecInit(sums.map { row =>
    MuxLookup(col, 0.U(7.W))(row.indices.map(j => j.U -> row(j)))
  }).asUInt
}
