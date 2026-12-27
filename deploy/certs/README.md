# Pinned CA chain for the NIC BharatMaps tile upstream

`bharatmaps-chain.pem` contains the two public X.509 certificates presented by
`bharatmaps.gov.in` that are not present in older system CA bundles:

1. Let's Encrypt intermediate `YR2` (issued by `ISRG Root YR`, valid to 2028-09-02).
2. Self-signed root `ISRG Root YR`.

They were extracted from the live TLS handshake of `https://bharatmaps.gov.in`
(`openssl s_client -showcerts`) and are used only by `app/basemap.py` when
verifying the single allowlisted tile upstream. TLS certificate verification
remains enabled; no private keys are stored here. Refresh this bundle if the
upstream rotates its CA chain.
