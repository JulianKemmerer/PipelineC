# Manual timing feedback planning

This is a discussion draft for improving the feedback in a manual timing loop.
The designer builds a configuration, identifies the path that limits the target
clock, changes the design or its register placement, and compares the next
build. The [CPU cycle search](cpu_planning.md#phase-12-cycle-reduction) is one
example. The same questions arise in datapaths, control logic and interfaces.

## Start with the evidence the compiler already has

`name_index.log` records source origins, instance paths, emitted identifiers
and pipeline variants. The sweep records timing evidence in
`sweep_history.json`, and the backend logs retain the tool's original report.
Review a few saved builds to see which questions still require searching across
files before deciding whether to extend a report or improve the presentation of
the existing data. [Name index](SYN_DESIGN.md#build-output-name_indexlog) ·
[Sweep design](SWEEP_DESIGN.md)

## Ideas to discuss

- **Trace timing paths to source.** Show the launch and capture endpoints and,
  when the backend provides an ordered path, identify the source instances it
  passes through. Keep the original cell and pin names available for follow-up.
  Show a definition and an instance's call site when both are known. How much
  attribution survives flattening, RAM inference, merged logic and imported
  aliases? A known sweep attribution case provides a fixture for this question.
  [Issue #389](issues_inventory.md#issue-389)
- **Show the register boundaries for the measured build.** Relate each
  endpoint to the actual variant and boundary, such as a state register, an
  automatic pipeline stage, an I/O register, or a mapped RAM pin. Show whether
  an existing automatic pipeline region covers the intervening logic. This
  could help a designer distinguish a path they can shorten with another
  automatic stage from one that requires changing control logic or an interface.
- **Compare timing across configurations.** Given two saved builds, show the
  effective stage and latency changes alongside the previous and current
  limiting paths. A newly limiting path can hide an improvement to the old one.
  When the old path is absent from the new report, show that its new delay is
  unknown. Keep clock requirements, timing source and build settings visible so
  a synthesis estimate and a routed measurement can be interpreted in context.
- **Put scoped estimates in context.** Make it easy to see whether a number is
  a combinational characterization, a particular pipelined variant, or a
  measurement of the integrated design. Preserve the effective latency and I/O
  registers used for the run. This would help when deciding whether to redesign
  logic, isolate it for another timing estimate, or investigate the path across
  module boundaries. [Scoped synthesis and delay estimates](SYN_DESIGN.md#5-scoped-synthesis-and-delay-estimates)

## Small first experiment, if the ideas are useful

Use two saved reports from a one-register change and one example with a
partially resolved path. Sketch what the reader would see using the existing
path records and name index. Check whether the sketch answers where the path
starts and ends, what changed, and how confidently those names map to source.
Use that result to decide whether any compiler change is worthwhile.
