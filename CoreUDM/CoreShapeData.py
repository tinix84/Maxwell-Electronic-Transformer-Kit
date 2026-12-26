import os

ScriptPath = os.path.dirname(__file__)


class CoreData:
    def _init_(self):
        pass

    def GetCoreShapes(self):
        # Number of dimensions of each core type; the table is shared with the etk package.
        InFile = open(os.path.join(ScriptPath, "CommonSettings.tab"), "r")
        InCoreShapes = {}
        for EL in InFile.read().replace("\r", "").split("\n"):
            InParams = EL.split("\t")
            if InParams[0] == "CoreDimensions":
                InCoreShapes[InParams[1]] = int(InParams[2])
        InFile.close()
        return InCoreShapes

    def GetCoreData(self):
        InCoreShapes = self.GetCoreShapes()
        InFile = open(os.path.join(ScriptPath, "CoreData.tab"), "r")
        FinalCoreDict = {}
        InRead = InFile.read().split("\n")
        InRead.pop(0)
        for EL in InRead:
            InParams = list(filter(None, EL.split("\t")))
            if len(InParams) == 0:
                pass
            else:
                SupName = InParams.pop(0)
                if not SupName in FinalCoreDict.keys():
                    FinalCoreDict[SupName] = {}
                CType = InParams.pop(0)
                if not CType in InCoreShapes.keys():
                    return None
                if not CType in FinalCoreDict[SupName].keys():
                    FinalCoreDict[SupName][CType] = {}
                CModel = InParams.pop(0)
                FinalCoreDict[SupName][CType][CModel] = []
                if len(InParams) != InCoreShapes[CType]:
                    return None
                for EachD in InParams:
                    FinalCoreDict[SupName][CType][CModel].append(float(EachD))

        InFile.close()
        return FinalCoreDict


if __name__ == "__main__":
    foo_core = CoreData()
    print(foo_core.GetCoreData())
