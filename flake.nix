{
  description = "Freeze and thaw AI coding-agent sessions running in tmux";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = forAll (pkgs: rec {
        agent-session-icebox = pkgs.callPackage ./package.nix { };
        default = agent-session-icebox;
      });

      apps = forAll (pkgs: {
        default = {
          type = "app";
          program = "${self.packages.${pkgs.stdenv.hostPlatform.system}.default}/bin/icebox";
          meta.description = "Freeze and thaw AI coding-agent sessions running in tmux";
        };
      });

      overlays.default = final: _prev: {
        agent-session-icebox = final.callPackage ./package.nix { };
      };

      checks = forAll (pkgs: {
        default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      });

      formatter = forAll (pkgs: pkgs.nixfmt);
    };
}
