// The macro owns the input latches and the output flops. Every clock
// launches a word, even when the controller discards its result.
module rv32_surf_exec #(
    parameter integer LATENCY = 1
) (
    input wire clk, reset, launch, sub,
    input wire [31:0] a, b,
    output wire valid,
    output wire [31:0] result
);
    // The mapping pass promotes this to an independent power-on clear pin.
    (* keep *) wire macro_clear;
    (* keep *) wire [64:0] word = launch ? {sub, b, a} : '0;
    wire [64:0] tx;
    (* keep *) wire [31:0] captured;
    (* keep *) logic [LATENCY:0] pending;

    for (genvar i = 0; i < 65; i++) begin : drive
        sky130_fd_sc_hd__buf_12 driver (.A(word[i]), .X(tx[i]));
    end
    compiled_region region (.clk, .clear(macro_clear), .tx, .captured);
    for (genvar i = 0; i < 32; i++) begin : isolate
        sky130_fd_sc_hd__buf_2 driver (.A(captured[i]), .X(result[i]));
    end

    always_ff @(posedge clk)
        pending <= reset ? '0 : {pending[LATENCY-1:0], launch};
    assign valid = pending[LATENCY];
endmodule
