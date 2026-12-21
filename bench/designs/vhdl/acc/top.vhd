-- The VHDL twin of designs/sv/acc/top.sv: a counting source, the accumulator, a stalling sink.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity top is
    port (
        clk       : in  std_logic;
        rst       : in  std_logic;
        sum       : out std_logic_vector(7 downto 0);
        sum_valid : out std_logic);
end entity;

architecture rtl of top is
    type req_t is record
        valid : std_logic;
        last  : std_logic;
        data  : std_logic_vector(7 downto 0);
    end record;
    signal cnt_q    : unsigned(7 downto 0);
    signal tick_q   : unsigned(3 downto 0);
    signal req      : req_t;
    signal in_ready, out_ready : std_logic;
begin
    process (clk)
    begin
        if rising_edge(clk) then
            if rst = '1' then
                cnt_q <= to_unsigned(1, 8);
                tick_q <= (others => '0');
            else
                tick_q <= tick_q + 1;
                if req.valid = '1' and in_ready = '1' then
                    cnt_q <= cnt_q + 1;
                end if;
            end if;
        end if;
    end process;

    req.valid <= '1' when rst = '0' and tick_q(2 downto 0) /= "111" else '0';
    req.last <= '1' when cnt_q(1 downto 0) = "00" else '0';
    req.data <= std_logic_vector(cnt_q);
    out_ready <= '1' when tick_q(1 downto 0) /= "00" else '0';

    u_acc : entity work.acc
        generic map (W => 8)
        port map (
            clk => clk, rst => rst, in_valid => req.valid, in_ready => in_ready,
            in_data => req.data, in_last => req.last, out_valid => sum_valid,
            out_ready => out_ready, out_data => sum);
end architecture;
