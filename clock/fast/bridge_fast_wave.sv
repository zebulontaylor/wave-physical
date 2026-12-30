`timescale 1ns/1ps

// Drive both this bridge and the datapath directly from tile_clk.
// Ignore transfers during reset. Each accepted launch at n has its
// result captured at n+2 and is readable on the rising edge at n+3.
module bridge_fast_wave (
    input  logic tile_clk, rst, run,
    output logic launch_enable, drained, read_valid
);
    (* async_reg = "true" *) logic [1:0] run_sync;
    logic [1:0] pending;
    assign launch_enable = run_sync[1];

    always_ff @(posedge tile_clk) begin
        if (rst) begin
            run_sync <= '0;
            pending <= '0;
            drained <= 1;
            read_valid <= 0;
        end else begin
            run_sync <= {run_sync[0], run};
            pending <= {pending[0], launch_enable};
            read_valid <= pending[1];
            drained <= !(launch_enable || |pending);
        end
    end
endmodule
