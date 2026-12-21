-- A counting source into the FIFO and a sink that drains it, both paced by a tick.
-- The VHDL twin of designs/sv/fifo/top.sv.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity top is
    port (
        clk   : in  std_logic;
        rst   : in  std_logic;
        data  : out std_logic_vector(7 downto 0);
        valid : out std_logic);
end entity;

architecture rtl of top is
    signal src_q : unsigned(7 downto 0);
    signal tick_q : unsigned(4 downto 0);
    signal in_valid, in_ready, out_ready : std_logic;
begin
    process (clk)
    begin
        if rising_edge(clk) then
            if rst = '1' then
                src_q <= to_unsigned(1, 8);
                tick_q <= (others => '0');
            else
                tick_q <= tick_q + 1;
                if in_valid = '1' and in_ready = '1' then
                    src_q <= src_q + 1;
                end if;
            end if;
        end if;
    end process;

    in_valid <= '1' when rst = '0' and tick_q(1 downto 0) /= "11" else '0';
    out_ready <= '0' when tick_q(4 downto 3) = "01" else '1';

    u_fifo : entity work.fifo
        generic map (W => 8, DEPTH => 4)
        port map (
            clk => clk, rst => rst, in_valid => in_valid, in_ready => in_ready,
            in_data => std_logic_vector(src_q), out_valid => valid, out_ready => out_ready,
            out_data => data);
end architecture;
