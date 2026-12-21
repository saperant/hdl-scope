# Example reports

Each folder holds a small design, the simulation traces it made (committed, so nothing has
to be simulated), a bug report written as Markdown (`report.md`) and the PDF that
`hdl-scope report` makes from it (`report.pdf`). Every diagram and listing in a PDF is
produced by the `hdl-scope` commands in the Markdown, from the design and trace indexes.

| folder | the bug | diagrams |
| --- | --- | --- |
| [acc-regression](acc-regression/report.pdf) | an accumulator drops bit 1 of one input item | two runs compared, the differing bit, the cycles around it, the logic in front of the register |
| [cdc-review](cdc-review/report.pdf) | a binary counter and a flag cross clock domains without synchronizers | the crossings by clock domain, a correct synchronizer, the run, the hazard drawn by hand |
| [csr-fields](csr-fields/report.pdf) | a control register field is written from the wrong bits of the bus | the register map of two runs from the design's struct type, the write and its effect, the logic |

To make one again (Icarus Verilog re-simulates when it is installed):

```
cd examples/acc-regression
./make.sh        # builds the indexes, then hdl-scope report report.md -o report.pdf
```
