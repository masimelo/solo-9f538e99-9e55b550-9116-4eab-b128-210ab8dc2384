# Telescope deformable-mirror adjustment console.
# Builds the C++17 solver library/CLI inside the image and runs the stdlib
# Python web service that loads the shared library via ctypes.
FROM debian:bookworm-slim AS build

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       g++ make python3 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY cpp/ /app/cpp/
RUN make -C /app/cpp clean all

# ---- runtime image: compiler not needed, only python3 + the .so -----------
FROM debian:bookworm-slim AS runtime

ENV DEBIAN_FRONTEND=noninteractive \
    MIRROR_HOST=0.0.0.0 \
    PORT=8080 \
    PYTHONUNBUFFERED=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=build /app/cpp/build /app/cpp/build
COPY server/ /app/server/
COPY web/ /app/web/
COPY samples/ /app/samples/

EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=5s --start-period=5s --retries=6 \
  CMD python3 -c "import urllib.request,sys; r=urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=5); sys.exit(0 if r.status==200 else 1)"

# The C++ library is loaded in-process by server/solver_client.py.
CMD ["python3", "/app/server/app.py"]
