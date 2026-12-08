# Survey Coding Studio evaluation fixture

Version 1.0, frozen on 1 December 2026 for the four-model comparison. The
100 original synthetic English comments depict a fictional public-service centre.
They contain no survey participant records. There are ten cases per codebook
category in a fixed, shuffled order. Cases include clear requests, mixed themes,
and borderline distinctions, such as a payment receipt versus an acknowledgement
of submitted documents.

The benchmark uses the same survey question and codebook as the demo. The
comments and references were drafted with AI assistance. Reference codes were
checked against the codebook before any comparison requests were sent. There
was no independent human annotation or agreement estimate. Equal category
counts describe this fixture. The measured accuracy applies to these synthetic
comments.

The inference request contains the question, codebook, and one comment. The
benchmark joins reference codes locally by the string ID. See the run files for
the SHA-256 of each scoring CSV.

| File | SHA-256 |
| --- | --- |
| responses.csv | `5a98bf596209463e7eb6aef2969f65bef9761c4a739cdff62531f59e9350406b` |
| gold.csv | `d78201e581fea942f20a6720572241552a757929c8d57f627d1483c82ab9ef11` |
| codebook.csv | `9dd6d574a67669be0180a3ced83ad5dc4e4d7e87185c5491f2c1ad47e292013d` |
