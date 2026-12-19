{
  lib,
  stdenvNoCC,
  python3,
  tmux,
  makeWrapper,
}:

stdenvNoCC.mkDerivation {
  pname = "agent-session-icebox";
  version = "0.1.0";

  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./icebox
      ./tests
    ];
  };

  nativeBuildInputs = [ makeWrapper ];

  dontConfigure = true;
  dontBuild = true;

  # Unit tests, plus end-to-end tests against a private tmux server.
  doCheck = true;
  nativeCheckInputs = [
    python3
    tmux
  ];
  checkPhase = ''
    runHook preCheck
    HOME=$TMPDIR python3 -m unittest discover -s tests -v
    runHook postCheck
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 icebox $out/bin/icebox
    substituteInPlace $out/bin/icebox \
      --replace-fail "#!/usr/bin/env python3" "#!${python3}/bin/python3"
    # Prefer the user's own tmux (it must match the running server);
    # fall back to nixpkgs' tmux if none is on PATH.
    wrapProgram $out/bin/icebox --suffix PATH : ${lib.makeBinPath [ tmux ]}
    runHook postInstall
  '';

  doInstallCheck = true;
  installCheckPhase = ''
    $out/bin/icebox --version
  '';

  meta = {
    description = "Freeze and thaw Claude Code, Codex, OpenCode and Goose sessions running in tmux";
    homepage = "https://github.com/fiq/agent-session-icebox";
    license = lib.licenses.mit;
    mainProgram = "icebox";
    platforms = lib.platforms.linux;
  };
}
