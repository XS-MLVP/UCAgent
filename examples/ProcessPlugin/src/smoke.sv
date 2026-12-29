// Check a carry across a four-bit addition.
module smoke;
    wire [4:0] sum = 4'd15 + 4'd1;
    initial begin
        #1;
        if (sum !== 5'd16) $fatal(1, "Unexpected sum %0d", sum);
        $display("PASS");
    end
endmodule
