`timescale 1ps/1fs

module parity_gate_tb;
    localparam int Words = 10000;
    logic clk;
    logic [63:0] data, stream [0:Words-1];
    wire result;
    parity_wave dut (.clk(clk), .data(data), .result(result));

    int period_ps, expect_cycles;
    realtime first_source, insertion, last_capture, last_change;
    int wrong_other;

    string trace;
    int trace_fd;

    always @(dut._126_.D)
        if (trace_fd)
            $fdisplay(trace_fd, "D %0d %b", longint'($realtime * 1000.0), dut._126_.D);

    always @(result) last_change = $realtime;

    initial begin
        #100000000;
        $fatal(1, "Clock or data stalled, clk=%b root=%b leaf=%b capture=%b",
               clk, dut.clknet_0_clk, dut.clknet_3_3__leaf_clk, dut._126_.CLK);
    end

    initial begin
        clk = 0;
        #50001;
        first_source = $realtime;
        forever begin
            clk = ~clk;
            #(period_ps / 2.0);
        end
    end

    initial begin
        if (!$value$plusargs("period_ps=%d", period_ps) ||
            !$value$plusargs("expect_cycles=%d", expect_cycles))
            $fatal(1, "Need +period_ps=<ps> +expect_cycles=<1|2>");
        if (period_ps <= 0 || (expect_cycles != 1 && expect_cycles != 2))
            $fatal(1, "Invalid clock period or expected latency");

        if ($value$plusargs("trace=%s", trace)) begin
            trace_fd = $fopen(trace, "w");
            if (!trace_fd) $fatal(1, "Cannot open %s", trace);
        end

        // Toggle each bit alone, then exercise simultaneous changes.
        stream[0] = 0;
        for (int i = 1; i <= 64; i++)
            stream[i] = stream[i-1] ^ (64'b1 << (i-1));
        for (int i = 65; i < Words; i++) begin
            stream[i] = stream[i-1] ^ (stream[i-1] << 13);
            stream[i] ^= stream[i] >> 7;
            stream[i] ^= stream[i] << 17;
        end

        // VCS resolves SDF filenames at compile time from build/vcs.
`ifdef CORNER_TT
        $sdf_annotate("../gate/tt.sdf", dut, , , "MAXIMUM");
`elsif CORNER_FF
        $sdf_annotate("../gate/ff.sdf", dut, , , "MAXIMUM");
`elsif CORNER_SS
        $sdf_annotate("../gate/ss.sdf", dut, , , "MAXIMUM");
`else
        $fatal(1, "Compile with CORNER_TT, CORNER_FF or CORNER_SS");
`endif
        #1;
        data = stream[0];
        // Count edges at the receiver. The source clock can be several
        // edges ahead of the launch bank when the tree is deep.
        for (int i = 0; i < Words + expect_cycles; i++) begin
            @(posedge dut._126_.CLK);
            if (i == 0) begin
                insertion = $realtime - first_source;
                $display("Receiver clock insertion %.3f ps", insertion);
                if (insertion < 100 || insertion > 10000)
                    $fatal(1, "Check SDF clock insertion %.3f ps", insertion);
            end else if ($rtoi($realtime - last_capture + 0.5) != period_ps)
                $fatal(1, "Unexpected clock spacing on edge %0d", i);
            last_capture = $realtime;
            if (trace_fd && i >= expect_cycles)
                $fdisplay(trace_fd, "C %0d %0d %b", longint'($realtime * 1000.0),
                          i - expect_cycles, ^stream[i-expect_cycles]);
            #(period_ps / 2.0);
            if (i + 1 < Words) data = stream[i+1];
            #(period_ps / 4.0);
            if (i < Words && dut.data_q !== stream[i])
                $fatal(1, "Launch %0d expected %h got %h", i, stream[i], dut.data_q);
            if (i >= expect_cycles) begin
                if (result !== ^stream[i-expect_cycles])
                    $fatal(1, "Capture %0d expected parity of word %0d (%b) got %b",
                           i, i-expect_cycles, ^stream[i-expect_cycles], result);
                if (i >= 2 && i < Words) begin
                    if (result !== ^stream[i-(3-expect_cycles)]) wrong_other++;
                    if (i == 3) begin
                        if (last_change - last_capture < 50)
                            $fatal(1, "Missing capture clock-to-Q delay");
                        $display("Capture to result %.3f ps", last_change - last_capture);
                    end
                end
            end
        end
        if (trace_fd) begin
            $fdisplay(trace_fd, "E %0d", longint'($realtime * 1000.0));
            $fclose(trace_fd);
        end
        if (wrong_other == 0) $fatal(1, "No distinction between capture epochs");
        $display("PASS parity_gate_tb period_ps=%0d expect_cycles=%0d checked=%0d other_epoch_mismatches=%0d",
                 period_ps, expect_cycles, Words, wrong_other);
        $finish;
    end
endmodule
