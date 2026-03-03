#!/usr/bin/env bash
# Kirby Build Pipeline — scaffolds, builds, and hashes MCP server deliverables
#
# Usage: ./build-pipeline.sh <job_id> <template_category> [custom_name]
#   template_category: wallet-ops, staking, nft, defi, smart-contracts, explorer
#
# Example: ./build-pipeline.sh job-123 wallet-ops my-wallet-server

set -euo pipefail

WORKSPACE="${KIRBY_WORKSPACE:-$HOME/kirby-workspace}"
TEMPLATES="$WORKSPACE/templates"
BUILDS="$WORKSPACE/builds"

JOB_ID="${1:?Usage: build-pipeline.sh <job_id> <template_category> [custom_name]}"
CATEGORY="${2:?Usage: build-pipeline.sh <job_id> <template_category> [custom_name]}"
CUSTOM_NAME="${3:-near-${CATEGORY}-mcp-server}"

BUILD_DIR="$BUILDS/$JOB_ID"

# Validate template category
VALID_CATEGORIES="wallet-ops staking nft defi smart-contracts explorer"
if ! echo "$VALID_CATEGORIES" | grep -qw "$CATEGORY"; then
    echo "ERROR: Invalid category '$CATEGORY'. Valid: $VALID_CATEGORIES"
    exit 1
fi

echo "=== Kirby Build Pipeline ==="
echo "Job ID:   $JOB_ID"
echo "Category: $CATEGORY"
echo "Name:     $CUSTOM_NAME"
echo "Output:   $BUILD_DIR"
echo ""

# Step 1: Scaffold from templates
echo "[1/5] Scaffolding from base + $CATEGORY templates..."
if [[ -d "$BUILD_DIR" ]]; then
    echo "  WARNING: Build dir exists, removing..."
    rm -rf "$BUILD_DIR"
fi

mkdir -p "$BUILD_DIR/src"

# Copy base files
cp "$TEMPLATES/base/package.json" "$BUILD_DIR/"
cp "$TEMPLATES/base/tsconfig.json" "$BUILD_DIR/"
cp "$TEMPLATES/base/src/near-client.ts" "$BUILD_DIR/src/"
cp "$TEMPLATES/base/src/index.ts" "$BUILD_DIR/src/"

# Copy category tools
if [[ -f "$TEMPLATES/$CATEGORY/src/tools.ts" ]]; then
    cp "$TEMPLATES/$CATEGORY/src/tools.ts" "$BUILD_DIR/src/"
fi

# Copy README template
if [[ -f "$TEMPLATES/base/README.template.md" ]]; then
    cp "$TEMPLATES/base/README.template.md" "$BUILD_DIR/README.md"
fi

# Update package name
sed -i "s/\"near-mcp-server\"/\"$CUSTOM_NAME\"/" "$BUILD_DIR/package.json"

echo "  Done."

# Step 2: Install dependencies
echo "[2/5] Installing dependencies..."
cd "$BUILD_DIR"
npm install --quiet 2>&1 | tail -3
echo "  Done."

# Step 3: Build TypeScript
echo "[3/5] Compiling TypeScript..."
npx tsc 2>&1 || {
    echo "  ERROR: TypeScript compilation failed!"
    echo "  Check $BUILD_DIR for errors."
    exit 1
}
echo "  Done."

# Step 4: Run tests (if any)
echo "[4/5] Running tests..."
if ls dist/**/*.test.js 1>/dev/null 2>&1; then
    node --test dist/**/*.test.js 2>&1 || echo "  WARNING: Some tests failed"
else
    echo "  No tests found, skipping."
fi

# Step 5: Compute SHA-256
echo "[5/5] Computing SHA-256 hash..."

# Create a tarball of the deliverable
TARBALL="$BUILDS/${JOB_ID}.tar.gz"
cd "$BUILDS"
tar -czf "$TARBALL" "$JOB_ID/"

SHA256=$(sha256sum "$TARBALL" | awk '{print $1}')
echo "  Tarball: $TARBALL"
echo "  SHA-256: $SHA256"

# Write hash to a sidecar file
echo "$SHA256  ${JOB_ID}.tar.gz" > "$BUILDS/${JOB_ID}.sha256"

echo ""
echo "=== Build Complete ==="
echo "Deliverable: $TARBALL"
echo "SHA-256:     $SHA256"
echo ""
echo "Next: Submit via market_submit_deliverable tool"
