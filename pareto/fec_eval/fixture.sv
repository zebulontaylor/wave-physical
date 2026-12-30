// Launch from solver registers through the same failed-key mux as fec_rx.
// The failed capture only terminates the path through bad && out_valid.
module fixture #(parameter integer PIPELINED = 0)(
    input wire clk, rst, in_valid, key_failed,
    input wire [159:0] locator,
    input wire [149:0] evaluator,
    output wire out_valid,
    output wire [79:0] delta,
    output wire [3:0] root_count,
    output reg failed_q
);
    reg rst_q, valid_q, key_failed_q;
    reg [159:0] locator_q;
    reg [149:0] evaluator_q;
    wire failed;
    always @(posedge clk) begin
        rst_q <= rst;
        valid_q <= in_valid;
        key_failed_q <= key_failed;
        locator_q <= locator;
        evaluator_q <= evaluator;
        failed_q <= failed;
    end
    fec_eval #(.PIPELINED(PIPELINED)) evaluate (
        .clk(clk), .rst(rst_q), .in_valid(valid_q),
        .locator(key_failed_q ? 160'd1 : locator_q),
        .evaluator(key_failed_q ? 150'd0 : evaluator_q),
        .out_valid(out_valid), .delta(delta), .root_count(root_count),
        .failed(failed));
endmodule
