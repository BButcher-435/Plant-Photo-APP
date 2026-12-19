/// Small shared pieces of the encyclopedia screens.
library;

import 'package:circuif/core/models/enums.dart';
import 'package:circuif/design_system/design_system.dart';
import 'package:circuif/l10n/generated/app_localizations.dart';
import 'package:material_ui/material_ui.dart';

/// Endemic, protected and IUCN chips (IUCN only when not null, `LC` or
/// `NE`).
List<Widget> speciesChips(
  AppLocalizations l10n, {
  required bool endemic,
  required bool protected,
  required IucnStatus? iucn,
}) => [
  if (endemic) const EndemicChip(),
  if (protected) const ProtectedChip(),
  if (iucn != null &&
      iucn != IucnStatus.lc &&
      iucn != IucnStatus.ne &&
      iucn != IucnStatus.unknown)
    InfoChip(label: l10n.socialIucn(iucn.wire)),
];
