# NGCC-PQC-TLS Pure

A local TLS 1.3 benchmark workbench for NGCC and NIST algorithms on OpenSSL + OQS, Tongsuo, and openHiTLS.

The workbench opens directly to the TLS settings page. Guests can run experiments and revisit their results in the same browser. Account sign-in remains available at `/login`.

The TLS page configures the backend, mode, algorithms, network, and sample count. The protocol benchmark preserves handshake CPU, network phase timing, and payload transfer. The transfer benchmark offers single-request, single-connection, and pooled-connection presets, plus custom message sizes, batching and pool size. Generated datasets are reproducible from their stored seed and workload. The results page provides progress, case comparisons, raw samples and CSV/JSON export.

The standalone Windows repository runs natively in WSL at [127.0.0.1:19538](http://127.0.0.1:19538) with its own SQLite database, Redis, and TLS listeners. Start it with `./experiment.ps1 start` or `./experiment.sh start`. See the [native WSL setup](docs/wsl-native.md) and [CPU measurement notes](docs/benchmark/tls-crypto-cpu-measurement.md).

The application framework is based on FastSoyAdmin and SoybeanAdmin. See [LICENSE](LICENSE). TLS libraries and algorithm implementations retain their original licenses.
