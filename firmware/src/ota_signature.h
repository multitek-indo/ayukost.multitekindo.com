#pragma once
// Development primitive: verify exact manifest bytes before parsing.
// The caller must supply an immutable, locally trusted public key,
// never a key obtained from the manifest, MQTT job or download server.
#include <stddef.h>
#include <stdint.h>
#include <mbedtls/pk.h>
#include <mbedtls/sha256.h>
#include <mbedtls/ecp.h>

namespace ayukost_ota {
inline bool verifyManifestSignature(
    const uint8_t* manifest, size_t manifestSize,
    const uint8_t* signature, size_t signatureSize,
    const uint8_t* trustedPem, size_t trustedPemSize) {
    if (!manifest || !manifestSize || manifestSize > 4096 ||
        !signature || !signatureSize || signatureSize > 72 ||
        !trustedPem || !trustedPemSize || trustedPemSize > 2048 ||
        trustedPem[trustedPemSize - 1] != 0) return false;
    uint8_t digest[32]{};
    if (mbedtls_sha256(manifest, manifestSize, digest, 0) != 0)
        return false;
    mbedtls_pk_context key;
    mbedtls_pk_init(&key);
    bool valid = false;
    if (mbedtls_pk_parse_public_key(&key, trustedPem, trustedPemSize) == 0 &&
        mbedtls_pk_can_do(&key, MBEDTLS_PK_ECDSA) &&
        mbedtls_pk_get_bitlen(&key) == 256 &&
        mbedtls_ecp_keypair_get_group_id(mbedtls_pk_ec(key)) == MBEDTLS_ECP_DP_SECP256R1) {
        valid = mbedtls_pk_verify(&key, MBEDTLS_MD_SHA256,
            digest, sizeof(digest), signature, signatureSize) == 0;
    }
    mbedtls_pk_free(&key);
    return valid;
}
// Signature success alone does not authorize a job. Strict manifest parsing,
// hardware compatibility, release policy, replay protection and image hash
// binding must be enforced before calling stageImage().
} // namespace ayukost_ota
