package dev.pocketcompute;

import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.io.PrintWriter;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;

/**
 * PocketCompute worker.
 *
 * The same class runs on the PC (plain JVM) and on Android (via app_process,
 * no app install needed), so PC and phone are compared on identical code.
 *
 * Protocol: one line per message, space separated, over TCP on 127.0.0.1.
 *   HELLO                      -> HELLO <cores> <java.vm.name>
 *   TASK <id> <name> <args..>  -> DONE <id> <result> <micros> | ERR <id> <message>
 *   EXIT                       -> process exits
 *
 * Each connection is served by its own thread and runs tasks one at a time,
 * so the host controls parallelism by how many connections it opens.
 */
public final class Worker {

    public static void main(String[] args) throws Exception {
        int port = args.length > 0 ? Integer.parseInt(args[0]) : 27183;
        ServerSocket server = new ServerSocket(port, 64, InetAddress.getByName("127.0.0.1"));
        System.out.println("READY " + server.getLocalPort() + " " + cores());
        System.out.flush();
        while (true) {
            final Socket socket = server.accept();
            Thread t = new Thread(new Runnable() {
                public void run() {
                    serve(socket);
                }
            });
            t.setDaemon(true);
            t.start();
        }
    }

    static int cores() {
        return Runtime.getRuntime().availableProcessors();
    }

    static void serve(Socket socket) {
        try {
            socket.setTcpNoDelay(true);
            BufferedReader in = new BufferedReader(new InputStreamReader(socket.getInputStream(), "UTF-8"));
            PrintWriter out = new PrintWriter(new BufferedWriter(new OutputStreamWriter(socket.getOutputStream(), "UTF-8")));
            String line;
            while ((line = in.readLine()) != null) {
                String[] p = line.trim().split(" ");
                if (p[0].equals("HELLO")) {
                    out.println("HELLO " + cores() + " " + System.getProperty("java.vm.name", "?").replace(' ', '_'));
                } else if (p[0].equals("EXIT")) {
                    System.exit(0);
                } else if (p[0].equals("TASK") && p.length >= 3) {
                    String id = p[1];
                    try {
                        long t0 = System.nanoTime();
                        long result = run(p);
                        long micros = (System.nanoTime() - t0) / 1000;
                        out.println("DONE " + id + " " + result + " " + micros);
                    } catch (Exception e) {
                        out.println("ERR " + id + " " + String.valueOf(e).replace('\n', ' '));
                    }
                } else {
                    out.println("ERR - unknown: " + line);
                }
                out.flush();
            }
        } catch (Exception ignored) {
            // connection closed by host
        } finally {
            try {
                socket.close();
            } catch (Exception ignored) {
            }
        }
    }

    static long run(String[] p) {
        String name = p[2];
        if (name.equals("prime_count")) {
            return primeCount(Long.parseLong(p[3]), Long.parseLong(p[4]));
        } else if (name.equals("mc_pi")) {
            return monteCarloPi(Long.parseLong(p[3]), Long.parseLong(p[4]));
        } else if (name.equals("sleep")) {
            try {
                Thread.sleep(Long.parseLong(p[3]));
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            return 0;
        }
        throw new IllegalArgumentException("unknown task " + name);
    }

    /** Count primes in [lo, hi) by trial division. CPU heavy, tiny input/output. */
    static long primeCount(long lo, long hi) {
        long count = 0;
        if (lo <= 2 && hi > 2) count++;
        long n = Math.max(lo, 3);
        if (n % 2 == 0) n++;
        for (; n < hi; n += 2) {
            boolean prime = true;
            for (long d = 3; d * d <= n; d += 2) {
                if (n % d == 0) {
                    prime = false;
                    break;
                }
            }
            if (prime) count++;
        }
        return count;
    }

    /** Monte Carlo estimate of pi: returns how many of `samples` points fall inside the unit circle. */
    static long monteCarloPi(long samples, long seed) {
        long x = seed * 0x9E3779B97F4A7C15L + 1; // xorshift64*, deterministic for a given seed
        long inside = 0;
        for (long i = 0; i < samples; i++) {
            x ^= x >>> 12; x ^= x << 25; x ^= x >>> 27;
            double a = ((x * 0x2545F4914F6CDD1DL) >>> 11) * 0x1.0p-53;
            x ^= x >>> 12; x ^= x << 25; x ^= x >>> 27;
            double b = ((x * 0x2545F4914F6CDD1DL) >>> 11) * 0x1.0p-53;
            if (a * a + b * b <= 1.0) inside++;
        }
        return inside;
    }
}
