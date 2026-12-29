import chisel3._
import chisel3.reflect.DataMirror
import chisel3.simulator.{HasSimulator, Randomization, Settings, SimulatedModule}
import chisel3.testing.HasTestingDirectory
import java.nio.file.{Files, Path}
import svsim.verilator.Backend.CompilationSettings

object Replay {
  // Instantiate the same RawModules as Emit.scala, not previously exported RTL.
  def design(id: String): Trial = id match {
    case "fifo0" => new ShiftFifo(8, 2, replace = false)
    case "fifo1" => new ShiftFifo(17, 3, replace = false)
    case "fifo2" => new ShiftFifo(17, 3, replace = true)
    case "mac0" => new Mac(5, 2, 1)
    case "mac1" => new Mac(9, 4, 2)
    case "arb0" => new Arb(2)
    case "arb1" => new Arb(5)
    case "cdc" => new EventBridge
    case "array0" => new Matrix(4, 4)
    case "array1" => new Matrix(3, 5)
    case "bus0" => new Bus(32, 2)
    case "bus1" => new Bus(64, 3)
  }

  def replay(module: SimulatedModule[Trial], test: ujson.Value): String = {
    val id = test("id").str
    val clocks = test("clocks").arr.map(_.str)
    val outputs = test("outputs").obj
    val pins = DataMirror.modulePorts(module.wrapped).toMap
    require(pins.keySet == test("inputs").obj.keySet ++ outputs.keySet)
    for ((group, dir) <- Seq("inputs" -> ActualDirection.Input, "outputs" -> ActualDirection.Output);
         (name, width) <- test(group).obj) {
      val data = pins(name)
      require(data.getWidth == width.num.toInt && DataMirror.directionOf(data) == dir, s"$id: $name")
    }
    val ports = pins.map { case (name, data) => name -> module.port(data) }
    val ctrl = module.controller
    clocks.foreach(name => ports(name).set(0))
    if (id == "cdc") ports("rst_n").set(1) // real assertion before the first edge
    ctrl.run(1)

    var pre = 0
    var post = 0
    var fields = 0
    var simultaneous = 0
    var idle = 0
    for ((row, step) <- test("rows").arr.zipWithIndex) {
      def check(phase: String): Unit = {
        for (name <- outputs.keys) {
          val want = BigInt(row(phase)(name).str)
          val got = ports(name).get(isSigned = false).asBigInt
          if (got != want) sys.error(s"$id step=$step $phase.$name expected=$want actual=$got")
          fields += 1
        }
      }

      for ((name, value) <- row("drive").obj) ports(name).set(BigInt(value.str))
      ctrl.run(2)
      if (row("pre") != ujson.Null) {
        check("pre")
        pre += 1
      }
      // All requested clocks change before a single evaluation, including coincident edges.
      val edges = clocks.filter(name => row("edges")(name).num == 1)
      if (edges.size == 2) simultaneous += 1
      if (clocks.nonEmpty && edges.isEmpty) idle += 1
      edges.foreach(name => ports(name).set(1))
      if (clocks.nonEmpty) ctrl.run(2)
      check("post")
      post += 1
      edges.foreach(name => ports(name).set(0))
      ctrl.run(1)
    }
    ctrl.completeInFlightCommands()
    val calendar = if (id == "cdc") s" simultaneous=$simultaneous idle=$idle" else ""
    s"PASS $id pre=$pre post=$post fields=$fields$calendar"
  }

  def main(args: Array[String]): Unit = {
    val root = Path.of(args(0)).toAbsolutePath
    val jobs = CompilationSettings.Parallelism.Uniform.default.withNum(3)
    val simulator = HasSimulator.simulators.verilator(
      verilatorSettings = CompilationSettings.default.withParallelism(Some(jobs))
    )
    val tests = ujson.read(Files.readString(root.resolve("vectors.json"))).arr
    for (test <- tests) {
      val id = test("id").str
      val directory = new HasTestingDirectory {
        override def getDirectory: Path = root.resolve(id)
      }
      val result = simulator.getSimulator(directory).simulate(
        module = design(id),
        chiselOpts = Array("--firtool-binary-path", args(1)),
        firtoolOpts = Array("--num-threads=3"),
        settings = Settings.defaultRaw[Trial].copy(randomization = Randomization.uninitialized)
      )(module => replay(module, test)).result
      println(result)
    }
  }
}
