package io.github.blo67source.mcfleet;

import org.bukkit.command.Command;
import org.bukkit.command.CommandSender;
import org.bukkit.command.ConsoleCommandSender;
import org.bukkit.command.RemoteConsoleCommandSender;
import org.bukkit.entity.Player;
import org.bukkit.plugin.java.JavaPlugin;

public final class PingPlugin extends JavaPlugin {
    @Override
    public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        if (!(sender instanceof ConsoleCommandSender) || sender instanceof RemoteConsoleCommandSender) {
            sender.sendMessage("This command is available only on the local server console.");
            return true;
        }
        if (args.length != 1 || !args[0].matches("[A-Za-z0-9_]{3,16}")) {
            return false;
        }
        Player player = getServer().getPlayerExact(args[0]);
        if (player == null) {
            sender.sendMessage("Requested player is not online.");
            return true;
        }
        int latency = player.getPing();
        sender.sendMessage(latency < 0 ? "Player ping is unavailable." : player.getName() + ": " + latency + " ms (estimated player ping)");
        return true;
    }
}
