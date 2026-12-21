-- A synchronous FIFO, DEPTH entries of W bits, with ready/valid on both sides.
-- The VHDL twin of designs/sv/fifo.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity fifo is
    generic (W : positive := 8; DEPTH : positive := 4);
    port (
        clk       : in  std_logic;
        rst       : in  std_logic;
        in_valid  : in  std_logic;
        in_ready  : out std_logic;
        in_data   : in  std_logic_vector(W - 1 downto 0);
        out_valid : out std_logic;
        out_ready : in  std_logic;
        out_data  : out std_logic_vector(W - 1 downto 0));
end entity;

architecture rtl of fifo is
    type mem_t is array (0 to DEPTH - 1) of std_logic_vector(W - 1 downto 0);
    signal mem : mem_t;
    signal wr_ptr_q, rd_ptr_q : natural range 0 to DEPTH - 1;
    signal count_q : natural range 0 to DEPTH;
    signal push, pop, in_ready_i, out_valid_i : std_logic;
begin
    in_ready_i <= '1' when count_q /= DEPTH else '0';
    out_valid_i <= '1' when count_q /= 0 else '0';
    push <= in_valid and in_ready_i;
    pop <= out_valid_i and out_ready;
    in_ready <= in_ready_i;
    out_valid <= out_valid_i;
    out_data <= mem(rd_ptr_q);

    process (clk)
    begin
        if rising_edge(clk) then
            if rst = '1' then
                wr_ptr_q <= 0;
                rd_ptr_q <= 0;
                count_q <= 0;
            else
                if push = '1' then
                    mem(wr_ptr_q) <= in_data;
                    wr_ptr_q <= (wr_ptr_q + 1) mod DEPTH;
                end if;
                if pop = '1' then
                    rd_ptr_q <= (rd_ptr_q + 1) mod DEPTH;
                end if;
                if push = '1' and pop = '0' then
                    count_q <= count_q + 1;
                elsif pop = '1' and push = '0' then
                    count_q <= count_q - 1;
                end if;
            end if;
        end if;
    end process;
end architecture;
