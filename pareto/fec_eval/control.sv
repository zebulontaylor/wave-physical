// Check each control transition and the three-cycle popcount from arbitrary register state.
module check(
    input wire clk, rst, in_valid, key_failed,
    input wire [159:0] locator,
    input wire [149:0] evaluator,
    output wire ok
);
    wire [309:0] state, first, advanced, seed;
    wire [7:0] roots, invalid;
    wire [79:0] delta;
    wire [3:0] root_count, phase4;
    wire [16:0] phase17;
    wire [18:0] valid;
    wire out_valid, failed, load, discard, active;
    fec_eval dut(.*);
    reg [309:0] next_state, next_seed;
    reg [18:0] next_valid;
    reg [3:0] next_count, next4;
    reg [16:0] next17;
    reg next_bad, next_load, next_discard, next_active;
    always @(posedge clk) begin
        next_state <= !load ? advanced : discard ? 310'd1 : seed;
        next_seed <= first;
        next_load <= !rst && in_valid;
        next_discard <= key_failed;
        next4 <= load ? 1 : (phase4 << 1) | (phase4 >> 3);
        next17 <= load ? 1 : (phase17 << 1) | (phase17 >> 16);
        next_active <= !rst && (load || (active && !(phase4[3] && phase17[16])));
        next_valid <= rst ? 0 : {valid[17:0], active};
        next_bad <= invalid != 0;
        next_count <= {3'd0,roots[0]} + {3'd0,roots[1]} + {3'd0,roots[2]} + {3'd0,roots[3]}
                    + {3'd0,roots[4]} + {3'd0,roots[5]} + {3'd0,roots[6]} + {3'd0,roots[7]};
    end
    assign ok = state == next_state && seed == next_seed && load == next_load &&
        discard == next_discard && active == next_active && valid == next_valid &&
        phase4 == next4 && phase17 == next17 && out_valid == next_valid[18] &&
        failed == (next_valid[18] && next_bad) && root_count == next_count;
endmodule
