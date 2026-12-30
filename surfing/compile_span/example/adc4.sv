module adc4_wave(
    input logic clk, cin,
    input logic [3:0] a, b,
    output logic [4:0] y
);
    logic [3:0] a_q, b_q;
    logic cin_q;
    always_ff @(posedge clk) begin
        a_q <= a;
        b_q <= b;
        cin_q <= cin;
        y <= {1'b0, a_q} + {1'b0, b_q} + cin_q;
    end
endmodule
