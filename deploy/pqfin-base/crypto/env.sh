#!/usr/bin/env bash

# Source this file inside the bound Ubuntu-24.04 WSL runtime.
_pqfin_crypto_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PQFIN_REPO_ROOT="$(cd -- "$_pqfin_crypto_dir/../../.." && pwd -P)"
PQFIN_CRYPTO_ROOT="$PQFIN_REPO_ROOT/.runtime/crypto"
PQFIN_CRYPTO_PREFIX="$PQFIN_CRYPTO_ROOT/install"

export PQFIN_REPO_ROOT PQFIN_CRYPTO_ROOT PQFIN_CRYPTO_PREFIX
export PATH="$PQFIN_CRYPTO_PREFIX/bin:$PQFIN_CRYPTO_PREFIX/nginx/sbin:$PATH"
export LD_LIBRARY_PATH="$PQFIN_CRYPTO_PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export OPENSSL_MODULES="$PQFIN_CRYPTO_PREFIX/lib/ossl-modules"
export OPENSSL_CONF="$PQFIN_CRYPTO_PREFIX/ssl/oqs-provider.cnf"

unset _pqfin_crypto_dir
