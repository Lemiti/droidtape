package dev.droidtape;

import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/**
 * Starts the uiautomator2 server so that only droidtape can use it.
 *
 * <p>The server's own entry point (com.github.uiautomator2.Console) listens on every network
 * interface and accepts anyone. This does the same setup, but listens on 127.0.0.1 and drops
 * connections that do not begin with the key in the DROIDTAPE_KEY environment variable.
 *
 * <p>uiautomator2 classes are used through reflection, so this compiles without them.
 */
public final class Launcher {
    private static final int KEY_TIMEOUT_MS = 5000;

    public static void main(String[] args) {
        try {
            String key = System.getenv("DROIDTAPE_KEY");
            if (key == null || key.length() < 32) {
                throw new IllegalArgumentException("DROIDTAPE_KEY is missing or too short");
            }
            run(Integer.parseInt(args[0]), key.getBytes(StandardCharsets.US_ASCII));
        } catch (Throwable e) {
            e.printStackTrace();
        }
        System.exit(1);
    }

    /** Mirrors Console.runServer in uiautomator2 3.15, apart from the server socket. */
    private static void run(int port, final byte[] key) throws Exception {
        final String base = "com.github.uiautomator2.";
        call(Class.forName("com.genymobile.scrcpy.Workarounds"), null, "apply", true, true);
        Class<?> shell = Class.forName("uiautomator.InstrumentShellWrapper");
        call(shell, call(shell, null, "getInstance"), "getContext");

        Class<?> rpcType = Class.forName("com.googlecode.jsonrpc4j.JsonRpcServer");
        Class<?> mapper = Class.forName("com.fasterxml.jackson.databind.ObjectMapper");
        Object rpc = rpcType.getConstructor(mapper, Object.class, Class.class).newInstance(
                mapper.getConstructor().newInstance(),
                create(base + "stub.AutomatorServiceImpl"),
                Class.forName(base + "stub.AutomatorService"));
        call(rpcType, rpc, "setShouldLogInvocationErrors", true);
        call(rpcType, rpc, "setErrorResolver", create(base + "Console$1"));
        call(Class.forName(base + "Console"), null, "setupTmpdir");

        Class<?> serverType = Class.forName(base + "stub.AutomatorHttpServer");
        Object server = serverType.getConstructor(int.class).newInstance(port);
        Class<?> factoryType = Class.forName("fi.iki.elonen.NanoHTTPD$ServerSocketFactory");
        Object factory = Proxy.newProxyInstance(
                factoryType.getClassLoader(), new Class<?>[] {factoryType},
                (proxy, method, arguments) -> new PrivateServerSocket(key));
        call(serverType, server, "setServerSocketFactory", factory);
        call(serverType, server, "route", "/jsonrpc/0", rpc);
        call(serverType, server, "start");
        while ((Boolean) call(serverType, server, "isAlive")) {
            Thread.sleep(500);
        }
    }

    private static Object create(String name) throws Exception {
        Constructor<?> constructor = Class.forName(name).getDeclaredConstructor();
        constructor.setAccessible(true);
        return constructor.newInstance();
    }

    /** Calls the public method with this name that accepts these arguments. */
    private static Object call(Class<?> type, Object target, String name, Object... arguments)
            throws Exception {
        for (Method method : type.getMethods()) {
            if (method.getName().equals(name) && accepts(method.getParameterTypes(), arguments)) {
                method.setAccessible(true);
                return method.invoke(target, arguments);
            }
        }
        throw new NoSuchMethodException(type.getName() + "." + name);
    }

    private static boolean accepts(Class<?>[] types, Object[] arguments) {
        if (types.length != arguments.length) {
            return false;
        }
        for (int i = 0; i < types.length; i++) {
            boolean fits = types[i] == boolean.class
                    ? arguments[i] instanceof Boolean : types[i].isInstance(arguments[i]);
            if (!fits) {
                return false;
            }
        }
        return true;
    }

    private static final class PrivateServerSocket extends ServerSocket {
        private final byte[] key;

        PrivateServerSocket(byte[] key) throws IOException {
            this.key = key;
        }

        @Override
        public void bind(SocketAddress address, int backlog) throws IOException {
            InetAddress loopback = InetAddress.getByAddress(new byte[] {127, 0, 0, 1});
            super.bind(
                    new InetSocketAddress(loopback, ((InetSocketAddress) address).getPort()),
                    backlog);
        }

        @Override
        public void bind(SocketAddress address) throws IOException {
            bind(address, 50);
        }

        @Override
        public Socket accept() throws IOException {
            KeyedSocket socket = new KeyedSocket(key);
            implAccept(socket);
            return socket;
        }
    }

    private static final class KeyedSocket extends Socket {
        private final byte[] key;

        KeyedSocket(byte[] key) {
            this.key = key;
        }

        @Override
        public InputStream getInputStream() throws IOException {
            return new KeyedInputStream(super.getInputStream(), this, key);
        }
    }

    /** Checks the key on first read, which happens on the connection's own thread. */
    private static final class KeyedInputStream extends FilterInputStream {
        private final Socket socket;
        private final byte[] key;
        private boolean open;

        KeyedInputStream(InputStream in, Socket socket, byte[] key) {
            super(in);
            this.socket = socket;
            this.key = key;
        }

        private synchronized void checkKey() throws IOException {
            if (open) {
                return;
            }
            int normalTimeout = socket.getSoTimeout();
            socket.setSoTimeout(KEY_TIMEOUT_MS);
            byte[] received = new byte[key.length];
            int length = 0;
            while (length < received.length) {
                int count = in.read(received, length, received.length - length);
                if (count < 0) {
                    break;
                }
                length += count;
            }
            if (!MessageDigest.isEqual(received, key)) {
                socket.close();
                throw new IOException("connection without the right key");
            }
            socket.setSoTimeout(normalTimeout);
            open = true;
        }

        @Override
        public int read() throws IOException {
            checkKey();
            return super.read();
        }

        @Override
        public int read(byte[] buffer, int offset, int length) throws IOException {
            checkKey();
            return super.read(buffer, offset, length);
        }

        @Override
        public int available() throws IOException {
            return open ? super.available() : 0;
        }
    }
}
