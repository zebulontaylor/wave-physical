`timescale 1ps/1fs

// SDF replaces these 1 ps defaults. The bench checks for clock and data delays.
module sky130_fd_sc_hd__dfxtp_1(input CLK, D, output Q);
    reg sample;
    always @(posedge CLK) sample <= D;
    buf (Q, sample);
    specify
        (posedge CLK => (Q : D)) = (1, 1);
    endspecify
endmodule

module sky130_fd_sc_hd__xor2_1(input A, B, output X);
    xor (X, A, B);
    specify
        if (B == 1'b0) (A => X) = (1, 1);
        if (B == 1'b1) (A => X) = (1, 1);
        if (A == 1'b0) (B => X) = (1, 1);
        if (A == 1'b1) (B => X) = (1, 1);
    endspecify
endmodule

module sky130_fd_sc_hd__xnor2_1(input A, B, output Y);
    xnor (Y, A, B);
    specify
        if (B == 1'b0) (A => Y) = (1, 1);
        if (B == 1'b1) (A => Y) = (1, 1);
        if (A == 1'b0) (B => Y) = (1, 1);
        if (A == 1'b1) (B => Y) = (1, 1);
    endspecify
endmodule

module sky130_fd_sc_hd__clkbuf_4(input A, output X);
    buf (X, A);
    specify
        (A => X) = (1, 1);
    endspecify
endmodule

// OpenROAD uses these cells as dummy clock loads with open outputs.
module sky130_fd_sc_hd__bufinv_16(input A, output Y);
    not (Y, A);
    specify
        (A => Y) = (1, 1);
    endspecify
endmodule

module sky130_fd_sc_hd__clkinv_1(input A, output Y);
    not (Y, A);
    specify
        (A => Y) = (1, 1);
    endspecify
endmodule

module sky130_fd_sc_hd__clkinv_2(input A, output Y);
    not (Y, A);
    specify
        (A => Y) = (1, 1);
    endspecify
endmodule

module sky130_fd_sc_hd__diode_2(input DIODE);
endmodule
